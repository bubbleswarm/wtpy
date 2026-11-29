'''
Descripttion: HFT参数寻优模块
version: 
Author: HeJ
Date: 2022-06-22 14:03:33
LastEditors: Wesley
LastEditTime: 2022-06-22 14:03:33
'''
import multiprocessing
import multiprocessing.connection
import time
import traceback
import json
import yaml

import os
import math
import numpy as np
import pandas as pd
from pandas import DataFrame as df
import datetime
from wtpy import WtBtEngine,EngineType
from wtpy.apps import WtBtAnalyst

def fmtNAN(val, defVal = 0):
    if math.isnan(val):
        return defVal

    return val

_COMPACT_TIME_FORMATS = {
    8: "%Y%m%d",
    12: "%Y%m%d%H%M",
    14: "%Y%m%d%H%M%S",
}
_DATETIME_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")

_SPAWN_CONTEXTS = {}


def _spawn_context():
    '''
    返回缓存的进程上下文\n

    默认使用spawn，只在本模块内取上下文，不修改全局的multiprocessing启动方式；
    可用环境变量WT_HFT_START_METHOD切换（例如forkserver），便于跨启动方式验证
    '''
    method = (os.environ.get("WT_HFT_START_METHOD") or "spawn").strip() or "spawn"
    context = _SPAWN_CONTEXTS.get(method)
    if context is None:
        context = multiprocessing.get_context(method)
        _SPAWN_CONTEXTS[method] = context
    return context


def _parse_trade_time(value):
    '''解析成交流水里的时间戳，兼容HFT和CTA两种回测引擎的输出格式'''
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    if len(text) == 0:
        raise ValueError("empty trade timestamp")

    if text.isdigit():
        # HFT引擎是%Y%m%d%H%M%S%f（带微秒），CTA引擎是%Y%m%d%H%M，按长度区分，
        # 不能只靠strptime试探，否则12位时间会被%f误解析
        if len(text) >= 14:
            candidates = ("%Y%m%d%H%M%S%f", "%Y%m%d%H%M%S")
        else:
            candidates = (_COMPACT_TIME_FORMATS.get(len(text)),)
        candidates = tuple(fmt for fmt in candidates if fmt)
    else:
        candidates = _DATETIME_TIME_FORMATS

    for fmt in candidates:
        try:
            return datetime.datetime.strptime(text, fmt)
        except ValueError:
            continue

    raise ValueError("unsupported trade timestamp: %s" % (text,))


def _load_logcfg_template():
    '''读取日志配置模板，返回模板内容和是否为yaml'''
    is_yaml = True
    fname = "logcfg_tpl.yaml"
    if not os.path.exists(fname):
        is_yaml = True
        fname = "logcfg_tpl.json"

    f = open(fname, "r")
    content = f.read()
    f.close()
    return content, is_yaml


def _render_logcfg(template: str, strategy_name: str, is_yaml: bool = True):
    '''把模板里的$NAME$替换成策略名，并转换成引擎需要的json字符串'''
    content = template.replace("$NAME$", strategy_name)
    if is_yaml:
        content = json.dumps(yaml.full_load(content))
    return content


def _release_engine_quietly(engine):
    '''异常路径下释放回测引擎，避免释放时的异常覆盖原始异常'''
    if engine is None:
        return

    release = getattr(engine, "release_backtest", None)
    if release is None:
        return

    try:
        release()
    except Exception:
        pass


def _split_tasks(tasks: list, worker_num: int):
    '''按工作进程数切分任务，任务数少于进程数时每组至少1个任务'''
    total_size = len(tasks)
    if total_size == 0:
        return []

    worker_num = int(worker_num) if worker_num else 1
    if worker_num < 1:
        worker_num = 1

    one_size = max(1, int(math.ceil(total_size / float(worker_num))))
    return [tasks[i:i + one_size] for i in range(0, total_size, one_size)]

def _wait_for_first_completion(tasks, timeout=None):
    '''等待任意一个任务回传结果或退出，返回已就绪的任务列表'''
    conns = dict()
    sentinels = dict()
    for task in tasks:
        if not task.is_started:
            continue
        conn = task.parent_conn
        if conn is not None:
            conns[conn] = task
        sentinels[task.sentinel] = task

    objects = list(conns.keys()) + list(sentinels.keys())
    if len(objects) == 0:
        return list(tasks)

    try:
        ready = multiprocessing.connection.wait(objects, timeout)
    except (OSError, ValueError) as error:
        # 不静默退化成"所有任务都就绪"，由调用方(finally)统一回收后抛出
        raise RuntimeError("等待优化器子进程失败: %s" % (error,)) from error

    done = list()
    for handle in ready:
        task = conns.get(handle) or sentinels.get(handle)
        if task is not None and task not in done:
            done.append(task)
    return done



def _child_entry(target, payload, conn):
    '''spawn子进程的入口，执行模块级任务函数并把结果或异常回传父进程'''
    try:
        try:
            result = target(payload)
        except BaseException as error:
            try:
                conn.send(("error", error, traceback.format_exc()))
            except BaseException:
                try:
                    conn.send(("error_text", "%s: %s" % (type(error).__name__, error), traceback.format_exc()))
                except BaseException:
                    pass
            raise
        else:
            try:
                conn.send(("result", result, ""))
            except BaseException as error:
                try:
                    conn.send(("error_text", "任务结果无法序列化: %s" % (error,), traceback.format_exc()))
                except BaseException:
                    pass
                raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


class _SpawnTask:
    '''
    单个spawn子进程任务的封装\n

    target必须是模块级可导入的函数，payload必须可pickle，
    父进程通过管道拿到结果或原始异常，并在close()时回收全部句柄
    '''

    def __init__(self, target, payload, name: str = None):
        self.target = target
        self.payload = payload
        self._context = _spawn_context()
        self._parent_conn, self._child_conn = self._context.Pipe(duplex=False)
        self._process = self._context.Process(
            target=_child_entry,
            args=(target, payload, self._child_conn),
            name=name or "wtpy-optimizer-worker"
        )
        self._started = False
        self._closed = False

    @property
    def process(self):
        return self._process

    @property
    def exitcode(self):
        return self._process.exitcode

    @property
    def parent_conn(self):
        return self._parent_conn

    @property
    def sentinel(self):
        return self._process.sentinel

    @property
    def is_started(self):
        return self._started

    def start(self):
        if self._started:
            raise RuntimeError("任务子进程已经启动")
        self._process.start()
        self._started = True
        self._close_child_conn()
        return self

    def _close_child_conn(self):
        conn = self._child_conn
        self._child_conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _close_handles(self):
        self._close_child_conn()
        conn = self._parent_conn
        self._parent_conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _remaining(self, deadline):
        if deadline is None:
            return None
        return max(0.0, deadline - time.monotonic())

    def _wait_for_message(self, deadline):
        '''等待子进程回传消息，返回('message', msg)/('eof', None)/('timeout', None)'''
        conn = self._parent_conn
        if conn is None:
            return ("eof", None)

        while True:
            try:
                ready = multiprocessing.connection.wait([conn, self._process.sentinel], self._remaining(deadline))
            except (OSError, ValueError):
                return ("eof", None)

            if not ready:
                return ("timeout", None)

            if conn in ready:
                try:
                    return ("message", conn.recv())
                except (EOFError, OSError):
                    return ("eof", None)

            # 子进程已退出，管道里可能还剩最后一条消息，先取干净再判定EOF
            try:
                if conn.poll(0):
                    return ("message", conn.recv())
            except (EOFError, OSError):
                pass
            return ("eof", None)

    def _kill(self):
        '''强制结束子进程并回收句柄，可以重复调用\n

        回收用无超时join：POSIX下带超时的join会走multiprocessing.connection.wait，
        外部把该函数替换成抛错时清理动作会反过来掩盖原始异常
        '''
        if self._process.is_alive():
            self._process.terminate()
            self._process.join()
        if self._process.is_alive():
            try:
                self._process.kill()
            except (AttributeError, OSError):
                pass
            self._process.join()
        self._close_handles()

    @staticmethod
    def _child_message_text(message, traceback_text):
        text = str(message)
        if traceback_text:
            text = "%s\n%s" % (text, traceback_text)
        return text

    @staticmethod
    def _raise_child_error(error, traceback_text):
        '''把子进程traceback挂到异常notes上再抛出，父进程不再丢栈'''
        if traceback_text:
            note = "子进程 traceback:\n%s" % (traceback_text,)
            try:
                error.add_note(note)
            except AttributeError:  # pragma: no cover - Python 3.10及更早
                pass
        raise error

    def join(self, timeout: float = None):
        '''
        等待子进程结果并回收进程\n

        必须先读管道再join：子进程返回值大于管道缓冲区时会阻塞在send()，
        先join会永久死锁。超时、EOF退出、回传异常三个分支都要显式处理
        '''
        if not self._started:
            raise RuntimeError("任务子进程还没有启动")

        deadline = None if timeout is None else time.monotonic() + timeout
        status, message = self._wait_for_message(deadline)

        if status == "timeout":
            self._kill()
            raise TimeoutError("任务子进程超时未结束: %s" % (self._process.name,))

        self._process.join(self._remaining(deadline))
        if self._process.is_alive():
            self._kill()
            raise RuntimeError("任务子进程发送结果后仍未退出: %s" % (self._process.name,))

        self._close_handles()

        if status == "eof" or message is None:
            raise RuntimeError("任务子进程异常退出，exitcode=%s" % (self._process.exitcode,))

        kind = message[0]
        traceback_text = message[2] if len(message) > 2 else ""
        if kind == "result":
            return message[1]
        if kind == "error":
            self._raise_child_error(message[1], traceback_text)
        raise RuntimeError(self._child_message_text(message[1], traceback_text))

    def terminate(self):
        '''强制结束子进程，可以重复调用；未启动成功的任务只回收句柄'''
        if not self._started:
            self._close_handles()
            return
        if self._process.is_alive():
            self._process.terminate()
        self._process.join()
        self._close_handles()

    def close(self):
        '''等待并回收子进程，可以重复调用；未启动成功的任务只回收句柄'''
        if self._closed:
            return
        if not self._started:
            self._close_handles()
            self._closed = True
            return
        if self._process.is_alive():
            self._process.join()
        if self._process.is_alive():
            self._process.terminate()
            self._process.join()
        self._close_handles()
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback_obj):
        self.close()
        return False


def _cleanup_task_quietly(task):
    '''回收单个子进程；清理阶段的异常只忽略，不掩盖正在传播的原始异常'''
    try:
        task.terminate()
    except Exception:
        pass
    try:
        task.close()
    except Exception:
        pass


def _run_in_subprocess(target, payload):
    '''启动一个spawn子进程执行任务并等待结果'''
    task = _SpawnTask(target, payload)
    try:
        task.start()
        return task.join()
    finally:
        task.close()


def execute_task_payload(payload: dict):
    '''
    执行单个回测任务，模块级定义，spawn子进程可以按模块导入\n

    这是真实的ET_HFT路径：使用ET_HFT引擎，按replayer的tick配置回放tick数据\n

    @payload 由WtHftOptimizer._build_task_payload生成的payload
    '''
    env_params = payload["env_params"]
    params = dict(payload["params"])
    name = params["name"]

    content = _render_logcfg(payload["logcfg_template"], name, payload.get("logcfg_is_yaml", True))

    time_range = (params["start_time"], params["end_time"])

    # 去掉多余的参数
    params.pop("start_time")
    params.pop("end_time")

    engine = WtBtEngine(eType=EngineType.ET_HFT, logCfg=content, isFile=False)
    try:
        engine.init(env_params["deps_dir"], env_params["cfgfile"])
        engine.configBacktest(time_range[0], time_range[1])
        engine.configBTStorage(mode=env_params["storage_type"], path=env_params["storage_path"],
                               storage=env_params["storage"])

        if payload.get("cpp_stra_module") is not None:
            params.pop("name")
            engine.setExternalHftStrategy(name, payload["cpp_stra_module"], payload.get("cpp_stra_type"), params)
        else:
            straInfo = payload["strategy_type"](**params)
            engine.set_hft_strategy(straInfo)

        engine.commitBTConfig()
        engine.run_backtest()
    except BaseException:
        _release_engine_quietly(engine)
        raise
    else:
        engine.release_backtest()

    analyze_result(name, time_range, params)
    return name


def execute_task_group_payload(payload: dict):
    '''
    执行一组回测任务（共用一个engine，避免多次io），模块级定义\n

    这是历史的"分组快速路径"：固定使用ET_CTA引擎 + K线回测，
    不读取tick、也不代表真实HFT回放；真实ET_HFT tick回测见execute_task_payload\n

    @payload 由WtHftOptimizer._build_task_group_payload生成的payload
    '''
    env_params = payload["env_params"]
    template = payload["logcfg_template"]

    names = list()
    engine = WtBtEngine(eType=EngineType.ET_CTA, logCfg=template, isFile=False)
    try:
        # 配置类型的参数相对固定
        engine.init(env_params["deps_dir"], env_params["cfgfile"])
        engine.configBTStorage(mode=env_params["storage_type"], path=env_params["storage_path"],
                               storage=env_params["storage"])

        # 遍历参数组
        for origin in payload["params"]:
            param = dict(origin)
            name = param["name"]

            engine.configBacktest(param["start_time"], param["end_time"])
            time_range = (param["start_time"], param["end_time"])

            # 去掉多余的参数
            param.pop("start_time")
            param.pop("end_time")

            if payload.get("cpp_stra_module") is not None:
                param.pop("name")
                engine.setExternalCtaStrategy(name, payload["cpp_stra_module"], payload.get("cpp_stra_type"), param)
            else:
                engine.set_cta_strategy(payload["strategy_type"](**param))

            engine.commitBTConfig()
            engine.run_backtest()

            analyze_result(name, time_range, param)
            names.append(name)
    except BaseException:
        _release_engine_quietly(engine)
        raise
    else:
        engine.release_backtest()

    return names


def analyze_result(strName: str, time_range: tuple, params: dict, output_root: str = "./outputs_bt"):
    '''
    回测结果分析，模块级定义，spawn子进程可以按模块导入\n

    分析逻辑本身不依赖优化器状态，这里复用WtHftOptimizer上的实现
    '''
    analyzer = WtHftOptimizer.__new__(WtHftOptimizer)
    analyzer.__ayalyze_result__(strName, time_range, params, output_root)

    filename = os.path.join(output_root, strName, "summary.json")
    f = open(filename, "r")
    content = f.read()
    f.close()
    return json.loads(content)


class ParamInfo:
    '''
    参数信息类
    '''
    def __init__(self, name:str, start_val = None, end_val = None, step_val = None, ndigits = 1, val_list:list = None):
        self.name = name    #参数名
        self.start_val = start_val  #起始值
        self.end_val = end_val      #结束值
        self.step_val = step_val    #变化步长
        self.ndigits = ndigits      #小数位
        self.val_list = val_list    #指定参数

    def gen_array(self):
        if self.val_list is not None:
            return self.val_list

        values = list()
        curVal = round(self.start_val, self.ndigits)
        while curVal < self.end_val:
            values.append(curVal)

            curVal += self.step_val
            curVal = round(curVal, self.ndigits)
            if curVal >= self.end_val:
                curVal = self.end_val
                break
        values.append(round(curVal, self.ndigits))
        return values

class WtHftOptimizer:
    '''
    参数优化器\n
    主要用于做策略参数优化的\n

    说明：历史行为中 go() 走的是"分组快速路径"（execute_task_group_payload，
    ET_CTA引擎 + K线回测，可一次复用engine跑多组参数）；真实的HFT tick回测在
    单任务路径（execute_task_payload，ET_HFT引擎 + replayer tick），由
    __execute_task__/__start_task__ 使用，需要tick数据与HFT策略
    '''
    def __init__(self, worker_num:int = 8):
        '''
        构造函数\n

        @worker_num 工作进程个数，默认为8，可以根据CPU核心数设置
        '''
        self.worker_num = worker_num
        self.running_worker = 0
        self.mutable_params = dict()
        self.fixed_params = dict()
        self.env_params = dict()

        self.cpp_stra_module = None
        return

    def add_mutable_param(self, name:str, start_val, end_val, step_val, ndigits = 1):
        '''
        添加可变参数\n

        @name       参数名\n
        @start_val  起始值\n
        @end_val    结束值\n
        @step_val   步长\n
        @ndigits    小数位
        '''
        self.mutable_params[name] = ParamInfo(name=name, start_val=start_val, end_val=end_val, step_val=step_val, ndigits=ndigits)

    def add_listed_param(self, name:str, val_list:list):
        '''
        添加限定范围的可变参数\n

        @name       参数名\n
        @val_list   参数值列表
        '''
        self.mutable_params[name] = ParamInfo(name=name, val_list=val_list)

    def add_fixed_param(self, name:str, val):
        '''
        添加固定参数\n

        @name       参数名\n
        @val        值\n
        '''
        self.fixed_params[name] = val
        return
    
    def set_strategy(self, typeName:type, name_prefix:str):
        '''
        设置策略\n

        @typeName       策略类名\n
        @name_prefix    命名前缀，用于自动命名用，一般为格式为"前缀_参数1名_参数1值_参数2名_参数2值"
        '''
        self.strategy_type = typeName
        self.name_prefix = name_prefix
        return

    def set_cpp_strategy(self, module:str, type_name:type, name_prefix:str):
        '''
        设置CPP策略\n

        @module         模块文件\n
        @typeName       策略类名\n
        @name_prefix    命名前缀，用于自动命名用，一般为格式为"前缀_参数1名_参数1值_参数2名_参数2值"
        '''
        self.cpp_stra_module = module
        self.cpp_stra_type = type_name
        self.name_prefix = name_prefix
        return

    def config_backtest_env(self, deps_dir:str, cfgfile:str="configbt.yaml", storage_type:str="csv", storage_path:str = None, storage:dict = None):
        '''
        配置回测环境\n

        @deps_dir   依赖文件目录\n
        @cfgfile    配置文件名\n
        @storage_type   存储类型，csv/bin等\n
        @storage_path   存储路径
        '''
        self.env_params["deps_dir"] = deps_dir
        self.env_params["cfgfile"] = cfgfile
        self.env_params["storage_type"] = storage_type
        self.env_params["storage"] = storage
        self.env_params["storage_path"] = storage_path

    def config_backtest_time(self, start_time:int, end_time:int):
        '''
        配置回测时间，可多次调用配置多个回测时间区间\n

        @start_time 开始时间，精确到分钟，格式如201909100930\n
        @end_time   结束时间，精确到分钟，格式如201909100930
        '''
        if "time_ranges" not in self.env_params:
            self.env_params["time_ranges"] = []

        self.env_params["time_ranges"].append([start_time,end_time])

    def _build_task_payload(self, params:dict):
        '''
        构造单个回测任务的payload\n

        payload只包含可pickle的数据，不包含优化器实例和绑定方法，
        因此可以交给spawn子进程执行\n

        @params kv形式的参数
        '''
        template, is_yaml = _load_logcfg_template()
        return {
            "env_params": dict(self.env_params),
            "strategy_type": getattr(self, "strategy_type", None),
            "cpp_stra_module": self.cpp_stra_module,
            "cpp_stra_type": getattr(self, "cpp_stra_type", None),
            "params": dict(params),
            "logcfg_template": template,
            "logcfg_is_yaml": is_yaml,
        }

    def _build_task_group_payload(self, params:list):
        '''
        构造一组回测任务的payload\n

        @params 参数组
        '''
        template, is_yaml = _load_logcfg_template()
        return {
            "env_params": dict(self.env_params),
            "strategy_type": getattr(self, "strategy_type", None),
            "cpp_stra_module": self.cpp_stra_module,
            "cpp_stra_type": getattr(self, "cpp_stra_type", None),
            "params": [dict(param) for param in params],
            "logcfg_template": template,
            "logcfg_is_yaml": is_yaml,
        }

    def __gen_tasks__(self, markerfile:str = "strategies.json"):
        '''
        生成回测任务
        '''
        param_names = self.mutable_params.keys()
        param_values = dict()
        # 先生成各个参数的变量数组
        # 并计算总的参数有多少组
        total_groups = 1
        for name in param_names:
            paramInfo = self.mutable_params[name]
            values = paramInfo.gen_array()
            param_values[name] = values
            total_groups *= len(values)

        #再生成最终每一组的参数dict
        param_groups = list()
        stra_names = dict()
        time_ranges = self.env_params["time_ranges"]
        for time_range in time_ranges:
            start_time = time_range[0]
            end_time = time_range[1]
            for i in range(total_groups):
                k = i
                thisGrp = self.fixed_params.copy()  #复制固定参数
                endix = ''
                for name in param_names:
                    cnt = len(param_values[name])
                    curVal = param_values[name][k%cnt]
                    tname = type(curVal)
                    if tname.__name__ == "list":
                        val_str  = ''
                        for item in curVal:
                            val_str += str(item)
                            val_str += "_"

                        val_str = val_str[:-1]
                        thisGrp[name] = curVal
                        endix += name 
                        endix += "_"
                        endix += val_str
                        endix += "_"
                    else:
                        thisGrp[name] = curVal
                        endix += name 
                        endix += "_"
                        endix += str(curVal)
                        endix += "_"
                    k = math.floor(k / cnt)

                endix = endix[:-1]
                straName = self.name_prefix + endix
                straName += "_%d_%d" % (start_time, end_time)
                thisGrp["name"] = straName
                thisGrp["start_time"] = start_time
                thisGrp["end_time"] = end_time
                stra_names[straName] = thisGrp
                param_groups.append(thisGrp)
        
        # 将每一组参数和对应的策略ID落地到文件中，方便后续的分析
        f = open(markerfile, "w")
        f.write(json.dumps(obj=stra_names, sort_keys=True, indent=4))
        f.close()
        return param_groups

    def __ayalyze_result__(self, strName:str, time_range:tuple, params:dict, output_root:str = "./outputs_bt"):
        folder = os.path.join(output_root, strName) + "/"
        df_closes = pd.read_csv(folder + "closes.csv",encoding="gbk")
        df_funds = pd.read_csv(folder + "funds.csv")
        
        df_closes["opentime"] = df_closes["opentime"].astype("str").apply(_parse_trade_time)
        df_closes["closetime"] = df_closes["closetime"].astype("str").apply(_parse_trade_time)
        if len(df_closes) > 0:
            df_closes["holdperiod"] = (df_closes["closetime"] - df_closes["opentime"]).dt.total_seconds()
        else:
            df_closes["holdperiod"] = pd.Series(dtype="float64")
        
        df_wins = df_closes[df_closes["profit"]>0]
        df_loses = df_closes[df_closes["profit"]<=0]

        total_win_holdperiod = df_wins["holdperiod"].sum()
        total_lose_holdperiod = df_loses["holdperiod"].sum()

        # 手续费口径：账户净盈亏和summary里的手续费必须用同一个数（全部funds行的合计）
        if len(df_funds) > 0:
            total_fee = float(df_funds["fee"].sum())
        else:
            total_fee = 0.0

        totaltimes = len(df_closes) # 总交易次数
        wintimes = len(df_wins)     # 盈利次数
        losetimes = len(df_loses)   # 亏损次数
        winamout = df_wins["profit"].sum()      #毛盈利
        loseamount = df_loses["profit"].sum()   #毛亏损
        trdnetprofit = winamout + loseamount    #交易净盈亏
        accnetprofit = trdnetprofit - total_fee #账户净盈亏
        winrate = wintimes / totaltimes if totaltimes>0 else 0      # 胜率
        avgprof = trdnetprofit/totaltimes if totaltimes>0 else 0    # 单次平均盈亏
        avgprof_win = winamout/wintimes if wintimes>0 else 0        # 单次盈利均值
        avgprof_lose = loseamount/losetimes if losetimes>0 else 0   # 单次亏损均值
        winloseratio = abs(avgprof_win/avgprof_lose) if avgprof_lose!=0 else "N/A"   # 单次盈亏均值比
            
        max_consecutive_wins = 0    # 最大连续盈利次数
        max_consecutive_loses = 0   # 最大连续亏损次数
        
        avg_time_in_winner = total_win_holdperiod/wintimes if wintimes>0 else "N/A"
        avg_time_in_loser = total_lose_holdperiod/losetimes if losetimes>0 else "N/A"

        consecutive_wins = 0
        consecutive_loses = 0
        for idx, row in df_closes.iterrows():
            profit = row["profit"]
            if profit > 0:
                consecutive_wins += 1
                consecutive_loses = 0
            else:
                consecutive_wins = 0
                consecutive_loses += 1
            
            max_consecutive_wins = max(max_consecutive_wins, consecutive_wins)
            max_consecutive_loses = max(max_consecutive_loses, consecutive_loses)

        if len(df_funds) > 0:
            yearRet = round(df_funds["closeprofit"].mean() * float(244), 3)
        else:
            yearRet = 0.0
        if len(df_funds) > 0:
            vol = (df_funds["closeprofit"].std() * np.sqrt(244)).round(3)
        else:
            vol = 0.0
        sr = yearRet / vol if vol else 0.0
        sr = np.round(sr, 3)
        if len(df_funds) > 0:
            df_funds["dd"] = (df_funds['dynbalance'].rolling(len(df_funds)+1,min_periods=1).max()- df_funds['dynbalance'])
            maxdd = df_funds["dd"].max()
            maxdd_rows = df_funds[df_funds['dd']==maxdd]["date"].values
            maxdd_t = maxdd_rows[0] if len(maxdd_rows) > 0 else "N/A"
        else:
            maxdd = 0.0
            maxdd_t = "N/A"
        maxdd = maxdd + 0.1
        cr = yearRet/ maxdd if maxdd else 0.0
        cr = np.round(cr,3)
        
        summary = params.copy()
        summary["开始时间"] = time_range[0]
        summary["结束时间"] = time_range[1]
        summary["总交易次数"] = totaltimes
        summary["手续费"] = total_fee
        summary["盈利次数"] = wintimes
        summary["亏损次数"] = losetimes
        summary["毛盈利"] = float(winamout)
        summary["毛亏损"] = float(loseamount)
        summary["交易净盈亏"] = float(trdnetprofit)
        summary["胜率"] = winrate*100
        summary["单次平均盈亏"] = avgprof
        summary["单次盈利均值"] = avgprof_win
        summary["单次亏损均值"] = avgprof_lose
        summary["单次盈亏均值比"] = winloseratio
        summary["最大连续盈利次数"] = max_consecutive_wins
        summary["最大连续亏损次数"] = max_consecutive_loses
        summary["平均盈利周期(s)"] = avg_time_in_winner
        summary["平均亏损周期(s)"] = avg_time_in_loser
        summary["平均账户收益率"] = accnetprofit/totaltimes if totaltimes>0 else 0
        summary["年均收入"] = yearRet
        summary["波动率"] = vol
        summary["夏普"] = sr
        summary["最大回撤"] = maxdd
        summary["最大回撤发生时间"] = str(maxdd_t)
        summary["卡玛"] = cr

        f = open(folder+"summary.json", mode="w")
        f.write(json.dumps(obj=summary, indent=4))
        f.close()

        return

    def __execute_task__(self, params:dict):
        '''
        执行单个回测任务\n

        @params kv形式的参数
        '''
        return execute_task_payload(self._build_task_payload(params))

    def __start_task__(self, params:dict):
        '''
        启动单个回测任务\n

        子进程只接收模块级任务函数和可pickle的payload，父进程等待并回收子进程\n

        @params kv形式的参数
        '''
        task = _SpawnTask(execute_task_payload, self._build_task_payload(params))
        try:
            task.start()
            task.join()
        finally:
            task.close()
            self.running_worker -= 1
            print("工作进程%d个" % (self.running_worker))

    def __start_task_group__(self, params:list):
        '''
        启动多个回测任务，来回测一组参数，这里共用一个engine，因此可以避免多次io\n
        @params 参数组
        '''
        return execute_task_group_payload(self._build_task_group_payload(params))

    def go(self, interval:float = 0.2, out_marker_file:str = "strategies.json", out_summary_file:str = "total_summary.csv"):
        '''
        启动优化器\n

        注意：go() 走的是历史上的分组快速路径（ET_CTA引擎 + K线回测，一次复用engine跑多组参数），
        引擎类型不会改变；真实ET_HFT tick回测由 execute_task_payload/单任务路径覆盖，
        需要tick数据并配合HFT策略\n

        @interval   时间间隔，单位秒
        @markerfile 标记文件名，回测完成以后分析会用到
        '''
        self.tasks = self.__gen_tasks__(out_marker_file)

        # 每个工作进程跑一组任务，任务数少于进程数时也要保证每组至少1个任务
        groups = _split_tasks(self.tasks, self.worker_num)
        tasks = list()
        try:
            for work_id, params in enumerate(groups, start=1):
                task = _SpawnTask(
                    execute_task_group_payload,
                    self._build_task_group_payload(params),
                    name="wtpy-hft-worker-%d" % work_id
                )
                tasks.append(task)
                task.start()
                print("工人%d开始工作" % (work_id))
        except BaseException:
            # 启动阶段就失败：把已经启动的worker全部回收，不能泄漏；
            # 清理异常不能掩盖启动阶段的原始异常
            for task in tasks:
                _cleanup_task_quietly(task)
            raise

        pending = list(tasks)
        errors = list()
        try:
            while pending:
                ready = _wait_for_first_completion(pending)
                for task in ready:
                    if task not in pending:
                        continue
                    pending.remove(task)
                    work_id = tasks.index(task) + 1
                    try:
                        task.join()
                    except BaseException as error:  # 首个异常立即中止，不再等慢worker
                        errors.append(error)
                    finally:
                        task.close()
                    print("工人%d结束工作" % (work_id))
                if errors:
                    break
        finally:
            for task in pending:
                _cleanup_task_quietly(task)

        if errors:
            raise errors[0]

        #开始汇总回测结果
        f = open(out_marker_file, "r")
        content = f.read()
        f.close()

        obj_stras = json.loads(content)
        total_summary = list()
        for straName in obj_stras:
            filename = "./outputs_bt/%s/summary.json" % (straName)
            if not os.path.exists(filename):
                print("%s不存在，请检查数据" % (filename))
                continue
                
            f = open(filename, "r")
            content = f.read()
            f.close()
            obj_summary = json.loads(content)
            total_summary.append(obj_summary)

        df_summary = df(total_summary)
        # df_summary = df_summary.drop(labels=["name"], axis='columns')
        df_summary.to_csv(out_summary_file, encoding='utf-8-sig')

    def analyze(self, out_marker_file:str = "strategies.json", out_summary_file:str = "total_summary.csv"):
        #开始汇总回测结果
        f = open(out_marker_file, "r")
        content = f.read()
        f.close()

        total_summary = list()
        obj_stras = json.loads(content)
        for straName in obj_stras:
            params = obj_stras[straName]
            filename = "./outputs_bt/%s/summary.json" % (straName)
            if not os.path.exists(filename):
                print("%s不存在，请检查数据" % (filename))
                continue
                
            time_range = (params["start_time"],params["end_time"])
            self.__ayalyze_result__(straName, time_range, params)
            
            f = open(filename, "r")
            content = f.read()
            f.close()
            obj_summary = json.loads(content)
            total_summary.append(obj_summary)

        df_summary = df(total_summary)
        df_summary = df_summary.drop(labels=["name"], axis='columns')
        df_summary.to_csv(out_summary_file)

    def analyzer(self, out_marker_file:str = "strategies.json", init_capital=500000, rf=0.02, annual_trading_days=240):
        for straname in json.load(open(out_marker_file, mode='r')).keys():
            try:
                analyst = WtBtAnalyst()
                analyst.add_strategy(straname, folder="./outputs_bt/%s/"%straname, init_capital=init_capital, rf=rf, annual_trading_days=annual_trading_days)
                analyst.run()
            except:
                pass

                
