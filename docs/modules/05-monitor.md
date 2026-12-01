# 05 · 监控服务（monitor/）

源码目录：`wtpy/monitor/`。这是一套基于 FastAPI / WebSocket 的 Web 监控台。

## 组件职责

| 文件 | 职责 |
| --- | --- |
| `WtMonSvr.py` | 核心 HTTP 服务：FastAPI + SessionMiddleware + GZip + 静态页面（console / mobile webui），提供登录、token（AES）与配置接口 |
| `PushSvr.py` | WebSocket 实时推送：按 groupid 订阅分组，后台 worker 线程把消息投递到服务端事件循环 |
| `DataMgr.py` | 组合数据读取与缓存，文件备份 |
| `EventReceiver.py` | 在 UDP 端口接收组合服务转发的事件 |
| `WatchDog.py` | 进程守护/自动调度 |
| `WtBtMon.py` | 回测任务管理 |
| `WtLogger.py` | 日志封装 |

## 实现方式要点

- HTTP 层用 FastAPI 路由 + `uvicorn` 运行；静态资源直接由 `static/` 目录挂载。
- WebSocket 推送用一把锁保护连接集合的增删与广播快照，后台线程不新建事件循环，而是把发送协程提交到捕获到的服务端 loop，并设置单条消息发送超时。
- 组合事件经 UDP 进入 `EventReceiver`，再由 `PushSvr` 按分组广播给前端。

已知开放问题（订阅鉴权、组校验、未订阅连接、worker 队列等）见 [../plans/refactoring-backlog.md](../plans/refactoring-backlog.md)。

部署侧配置见 [../../deploy/docker/README.md](../../deploy/docker/README.md)。

返回：[模块总览](README.md) · [文档索引](../README.md)
