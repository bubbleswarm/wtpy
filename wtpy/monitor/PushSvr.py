from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from .WtLogger import WtLogger
import asyncio
import concurrent.futures
import json
import threading
import time

class PushServer:

    def __init__(self, app:FastAPI, dataMgr, logger:WtLogger = None):
        self.app = app
        self.dataMgr = dataMgr
        self.logger = logger
        self.ready = False

        # 连接的增删(connect/disconnect/on_subscribe_group)和广播前的连接快照
        # 都在同一把锁内完成，保证 worker 线程看到的总是一致的连接集合
        self.active_connections = list()
        self.lock = threading.Lock()

        self.mutex = threading.Lock()
        self.messages = list()
        self.worker:threading.Thread = None
        self.stopped = False

        # 真实的服务器事件循环，由异步连接路径(asyncio.get_running_loop)捕获。
        # 后台线程只能把发送协程提交到这个循环，绝不能在 worker 线程里新建循环
        self.server_loop:asyncio.AbstractEventLoop = None
        # 单条消息发送的超时时间，避免慢客户端/半开连接卡死 worker
        self.send_timeout:float = 5.0

    def _log_info(self, message:str):
        if self.logger is not None:
            self.logger.info(message)

    def _log_error(self, message:str):
        if self.logger is not None:
            self.logger.error(message)

    @staticmethod
    def _session_of(ws):
        try:
            return ws.session
        except Exception:
            return None

    @staticmethod
    def _normalize_groupid(value):
        # notifyGrp* 的 groupid 都是 str，而订阅请求来自 JSON，可能带数字。
        # 订阅时统一规范化为 str，保证客户端发送的 1 能匹配服务端广播的 "1"；
        # None/布尔/浮点/空串等无效值返回 None，调用方忽略请求、保持既有订阅状态
        if isinstance(value, bool):
            return None
        if isinstance(value, str):
            return value if len(value) != 0 else None
        if isinstance(value, int):
            return str(value)
        return None

    def _log_connection_event(self, ws, action:str):
        session = self._session_of(ws)
        if session is None:
            return
        tInfo = session.get("tokeninfo")
        if tInfo is not None:
            self._log_info(f"{tInfo['loginid']} {action}")

    def _remove_connection_locked(self, ws) -> bool:
        # 登记表按连接对象身份维护：HTTPConnection 虽然是 Mapping，但 Starlette 刻意用
        # object.__eq__/__hash__ 覆盖了 abc.Mapping 的内容比较；这里显式按身份匹配，
        # 不依赖该实现细节，也绝不做 scope 内容比较
        for index, conn in enumerate(self.active_connections):
            if conn is ws:
                del self.active_connections[index]
                return True
        return False

    def _has_connection_locked(self, ws) -> bool:
        return any(conn is ws for conn in self.active_connections)

    async def connect(self, ws: WebSocket):
        # 等待连接
        await ws.accept()

        # 这段代码运行在 uvicorn 的事件循环里，get_running_loop 拿到的就是
        # 真正服务该连接的循环，broadcast 后续必须把发送提交到这个循环
        loop = asyncio.get_running_loop()

        if "tokeninfo" in ws.session:
            tInfo = ws.session["tokeninfo"]
            if tInfo is not None:
                self._log_info(f"{tInfo['loginid']} connected")
            # 存储ws连接对象
            with self.lock:
                self.server_loop = loop
                self.active_connections.append(ws)

    def disconnect(self, ws: WebSocket):
        # 关闭时 移除ws对象。worker 清理失效连接时可能已经移除过，这里必须幂等
        removed = False
        with self.lock:
            removed = self._remove_connection_locked(ws)
        if removed:
            self._log_connection_event(ws, "disconnected")

    @staticmethod
    async def send_personal_message(data: dict, ws: WebSocket):
        # 发送个人消息
        await ws.send_json(data)

    def _snapshot_targets(self, groupid:str):
        # 在锁内完成连接快照和 groupid 过滤，之后不再持锁：
        # 持锁等待事件循环里的发送会造成 worker 线程和 uvicorn 循环互锁
        with self.lock:
            loop = self.server_loop
            targets = list()
            for ws in self.active_connections:
                session = self._session_of(ws)
                if len(groupid)!=0 and session is not None and "groupid" in session and session["groupid"]!=groupid:
                    continue
                targets.append(ws)
        return loop, targets

    def _discard_connection(self, ws, loop):
        # 把失效连接从连接集合里剔除，并尽力关闭，避免死连接一直参与广播
        with self.lock:
            self._remove_connection_locked(ws)

        close = getattr(ws, "close", None)
        if close is None:
            return
        try:
            future = asyncio.run_coroutine_threadsafe(close(), loop)
        except Exception as e:
            self._log_error(f"close stale connection failed: {e}")
            return
        future.add_done_callback(self._on_stale_closed)

    def _on_stale_closed(self, future):
        if future.cancelled():
            return
        error = future.exception()
        if error is not None:
            self._log_error(f"close stale connection failed: {error}")

    def broadcast(self, data: dict, groupid:str=""):
        loop, targets = self._snapshot_targets(groupid)

        # 没有目标连接就直接跳过，不创建任何事件循环
        if len(targets) == 0:
            return

        if loop is None or loop.is_closed():
            self._log_error("broadcast skipped: server event loop is not available")
            return

        futures = list()
        # 把发送协程提交到服务器自己的循环，worker 线程只负责等待和清理
        for ws in targets:
            try:
                future = asyncio.run_coroutine_threadsafe(ws.send_json(data), loop)
            except Exception as e:
                self._log_error(f"broadcast submit failed: {e}")
                self._discard_connection(ws, loop)
                continue
            futures.append((ws, future))

        if len(futures) == 0:
            return

        _, not_done = concurrent.futures.wait(
            [future for _, future in futures], timeout=self.send_timeout)

        for ws, future in futures:
            if future in not_done:
                future.cancel()
                self._log_error(f"broadcast timeout after {self.send_timeout}s, dropping connection")
                self._discard_connection(ws, loop)
                continue
            if future.cancelled():
                self._log_error("broadcast cancelled, dropping connection")
                self._discard_connection(ws, loop)
                continue
            error = future.exception()
            if error is not None:
                self._log_error(f"broadcast failed: {error}")
                self._discard_connection(ws, loop)

    def on_subscribe_group(self, ws:WebSocket, data:dict):
        tokenInfo = None
        with self.lock:
            if not self._has_connection_locked(ws):
                return

            if "groupid" not in data:
                return

            groupid = self._normalize_groupid(data["groupid"])
            if groupid is None:
                # 无效订阅值：明确忽略，保持未订阅/既有订阅状态，也不影响空串广播语义
                return

            session = self._session_of(ws)
            if session is not None:
                tokenInfo = session.get("tokeninfo")
                session["groupid"] = groupid

        if tokenInfo is not None:
            self._log_info("{}@{} subscribed group {}".format(tokenInfo["loginid"], tokenInfo["loginip"] , groupid))

    def run(self):
        app = self.app
        @app.websocket("/")
        async def ws_listen(ws:WebSocket):
            try:
                await self.connect(ws)
                while True:
                    data = await ws.receive_text()
                    try:
                        req = json.loads(data)
                        tp = req["type"]
                        if tp == 'subscribe':
                            self.on_subscribe_group(ws,req)
                            await self.send_personal_message(req, ws)
                        elif tp == 'heartbeat':
                            await self.send_personal_message({"type":"heartbeat", "message":"pong"}, ws)
                    except Exception:
                        continue

            except WebSocketDisconnect:
                self.disconnect(ws)
            except Exception as e:
                self._log_error(f"websocket connection error: {e}")
                self.disconnect(ws)
        self.ready = True

        self.worker = threading.Thread(target=self.loop, daemon=True)
        self.worker.start()

    def loop(self):
        while not self.stopped:
            if len(self.messages) == 0:
                time.sleep(1)
                continue

            with self.mutex:
                messages = self.messages.copy()
                self.messages = []

            for msg in messages:
                # gplog/gpevt/chnlevt 都按 groupid 隔离投递；历史消息缺失 groupid 时
                # 按空串处理，沿用"空 groupid = 广播给所有连接(含未订阅连接)"的既有语义
                self.broadcast(msg, msg.get("groupid", ""))

    def notifyGrpLog(self, groupid, tag:str, time:int, message):
        if not self.ready:
            return

        with self.mutex:
            self.messages.append({"type":"gplog", "groupid":groupid, "tag":tag, "time":time, "message":message})

    def notifyGrpEvt(self, groupid, evttype):
        if not self.ready:
            return

        with self.mutex:
            self.messages.append({"type":"gpevt", "groupid":groupid, "evttype":evttype})

    def notifyGrpChnlEvt(self, groupid, chnlid, evttype, data):
        if not self.ready:
            return

        with self.mutex:
            self.messages.append({"type":"chnlevt", "groupid":groupid, "channel":chnlid, "data":data, "evttype":evttype})
