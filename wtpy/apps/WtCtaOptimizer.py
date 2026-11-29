import multiprocessing
import time
import json
import yaml
import datetime
import ctypes
import importlib
import traceback

import os
import math
import pandas as pd
from pandas import DataFrame as df

from wtpy import WtBtEngine,EngineType
from wtpy.apps import WtBtAnalyst
from wtpy.apps.WtBtAnalyst import summary_analyze
from wtpy.WtMsgQue import WtMsgQue,WtMQServer

def fmtNAN(val, defVal = 0):
    if math.isnan(val):
        return defVal

    return val

mq = WtMsgQue()
class OptimizeNotifier:
    def __init__(self, url:str):
        self._url = url
        self._server:WtMQServer = None

    def run(self):
        self._server = mq.add_mq_server(self._url)

    def publish(self, topic:str, message:str):
        if self._server is None:
            return
        self._server.publish_message(topic, message)

    def on_start(self, pgroups:int):
        data = {
            "pgroups":pgroups
        }
        self.publish("OPT_START", json.dumps(data))

    def on_stop(self, pgroups:int, elapse:int):
        data = {
            "pgroups": pgroups,
            "elapse":int(elapse)
        }
        self.publish("OPT_STOP", json.dumps(data))

    def on_state(self, pgroups:int, done:int, progress:float, elapse:float):
        data = {
            "pgroups": pgroups,
            "done": done,
            "progress":progress,
            "elapse":int(elapse)
        }
        self.publish("OPT_STATE", json.dumps(data))

def ayalyze_result(strName:str, time_range:tuple, params:dict, capital = 5000000, rf = 0, period = 240):
    folder = "./outputs_bt/%s/" % (strName)
    df_closes = pd.read_csv(folder + "closes.csv")
    df_funds = pd.read_csv(folder + "funds.csv")

    df_wins = df_closes[df_closes["profit"]>0]
    df_loses = df_closes[df_closes["profit"]<=0]

    ay_WinnerBarCnts = df_wins["closebarno"]-df_wins["openbarno"]
    ay_LoserBarCnts = df_loses["closebarno"]-df_loses["openbarno"]

    total_winbarcnts = ay_WinnerBarCnts.sum()
    total_losebarcnts = ay_LoserBarCnts.sum()

    total_fee = df_funds.iloc[-1]["fee"]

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
    
    avg_bars_in_winner = total_winbarcnts/wintimes if wintimes>0 else "N/A"
    avg_bars_in_loser = total_losebarcnts/losetimes if losetimes>0 else "N/A"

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

    # 逐日绩效分析
    summary_by_day = summary_analyze(df_funds, capital, rf, period)

    summary = params.copy()
    summary["开始时间"] = time_range[0]
    summary["结束时间"] = time_range[1]
    summary["回测天数"] = summary_by_day["days"]
    summary["区间收益率%"] = summary_by_day["total_return"]
    summary["日胜率%"] = summary_by_day["win_rate"]
    summary["年化收益率%"] = summary_by_day["annual_return"]
    summary["最大回撤%"] = summary_by_day["max_falldown"]
    summary["Calmar"] = summary_by_day["calmar_ratio"]
    summary["Sharpe"] = summary_by_day["sharpe_ratio"]
    summary["总交易次数"] = totaltimes
    summary["盈利次数"] = wintimes
    summary["亏损次数"] = losetimes
    summary["毛盈利"] = float(winamout)
    summary["毛亏损"] = float(loseamount)
    summary["账户净盈亏"] = float(accnetprofit)
    summary["逐笔胜率%"] = winrate*100
    summary["逐笔平均盈亏"] = avgprof
    summary["逐笔平均净盈亏"] = accnetprofit/totaltimes
    summary["逐笔平均盈利"] = avgprof_win
    summary["逐笔逐笔亏损"] = avgprof_lose
    summary["逐笔盈亏比"] = winloseratio
    summary["最大连续盈利次数"] = max_consecutive_wins
    summary["最大连续亏损次数"] = max_consecutive_loses
    summary["平均盈利周期"] = avg_bars_in_winner
    summary["平均亏损周期"] = avg_bars_in_loser

    f = open(folder+"summary.json", mode="w")
    f.write(json.dumps(obj=summary, indent=4))
    f.close()

    return

# 优化器统一使用的多进程启动方式
# Python3.14起Linux默认的启动方式已经变成forkserver，为了保证跨平台行为一致，
# 优化器内部统一显式使用spawn上下文，不依赖进程的全局默认启动方式，
# 也不在模块导入阶段调用multiprocessing.set_start_method
WORKER_START_METHOD = "spawn"


def get_optimizer_mp_context():
    '''
    获取优化器统一使用的multiprocessing上下文，固定为spawn
    '''
    return multiprocessing.get_context(WORKER_START_METHOD)


def build_default_log_cfg():
    '''
    构建默认的日志配置\n
    没有logcfg_tpl模板文件时也必须给出带root logger的合法配置，
    否则原生引擎初始化日志时会抛std::runtime_error并直接abort
    （Linux实测：logCfg="{}" -> "root logger can not be null" -> SIGABRT/exitcode=6）
    '''
    return {"root": {"level": "info", "sinks": list()}}


def build_strategy_reference(strategy_type):
    '''
    生成策略类的可pickle引用信息，子进程根据引用信息自行导入策略类\n

    @strategy_type  策略类型
    '''
    if strategy_type is None:
        return None

    module_name = getattr(strategy_type, "__module__", None)
    qualname = getattr(strategy_type, "__qualname__", None)
    if not module_name or not qualname or "<locals>" in qualname:
        raise ValueError(f"策略类{strategy_type}必须定义在可导入的模块中（模块级类），"
            f"spawn子进程需要通过模块导入的方式才能自行加载策略")

    return {"module": module_name, "qualname": qualname}


def load_strategy(strategy_ref):
    '''
    在子进程中根据引用信息导入策略类\n

    @strategy_ref   策略引用信息，由build_strategy_reference生成
    '''
    target = importlib.import_module(strategy_ref["module"])
    for name in strategy_ref["qualname"].split("."):
        target = getattr(target, name)

    if not isinstance(target, type):
        raise TypeError(f"策略引用{strategy_ref}指向的不是一个类型")

    return target


def build_task_group_payload(env_params, gpName:str, params:list, counter, capital = 5000000, rf = 0, period = 240,
    strategy_type = None, cpp_stra_module = None, cpp_stra_type = None, errors = None):
    '''
    生成传给子进程的payload\n
    payload只允许包含可pickle的配置和原生类型，策略类会被转换成模块引用信息，
    由子进程自行导入；这里不传递优化器实例、self、绑定方法或者已经初始化的原生引擎\n

    @env_params     回测环境配置
    @gpName         工作组名称
    @params         该工作组要回测的参数组
    @counter        进度计数器（Manager代理）
    @errors         异常信息收集列表（Manager代理，可以为空）
    '''
    env_copy = dict()
    for key, val in env_params.items():
        env_copy[key] = val.copy() if isinstance(val, dict) else val

    return {
        "group_name": gpName,
        "env_params": env_copy,
        "params": [param_info.copy() for param_info in params],
        "counter": counter,
        "capital": capital,
        "rf": rf,
        "period": period,
        "strategy_ref": build_strategy_reference(strategy_type),
        "cpp_stra_module": cpp_stra_module,
        "cpp_stra_type": cpp_stra_type,
        "errors": errors
    }


def build_worker_batches(total_size:int, worker_num:int):
    '''
    计算实际需要的工作进程数，以及每个进程负责的参数组数量\n
    参数组比工作进程少时不会产生空任务进程，参数组在进程之间尽量均分，不丢也不重\n

    @total_size     参数组总数
    @worker_num     期望的工作进程数
    '''
    if worker_num <= 0:
        raise ValueError(f"worker_num必须为正整数，当前值为{worker_num}")

    worker_cnt = min(worker_num, total_size)
    if worker_cnt <= 0:
        return list()

    base_cnt = total_size // worker_cnt
    extra_cnt = total_size % worker_cnt
    batches = list()
    for i in range(worker_cnt):
        batches.append(base_cnt + (1 if i < extra_cnt else 0))

    return batches


def run_task_group(payload:dict):
    '''
    spawn子进程的入口函数，必须是模块级可导入函数\n
    子进程内部导入策略、初始化原生引擎，并在结束时（含异常）释放原生引擎\n

    @payload    由build_task_group_payload生成的payload
    '''
    try:
        start_task_group(
            env_params=payload["env_params"],
            gpName=payload["group_name"],
            params=payload["params"],
            counter=payload["counter"],
            capital=payload["capital"],
            rf=payload["rf"],
            period=payload["period"],
            cpp_stra_module=payload["cpp_stra_module"],
            cpp_stra_type=payload["cpp_stra_type"],
            strategy_ref=payload["strategy_ref"])
    except BaseException:
        errors = payload.get("errors")
        if errors is not None:
            try:
                errors.append(f"{payload.get('group_name')}: {traceback.format_exc()}")
            except Exception:
                pass
        raise


def start_task_group(env_params, gpName:str, params:list, counter, capital = 5000000, rf = 0, period = 240, 
    strategy_type = None, cpp_stra_module = None, cpp_stra_type = None, strategy_ref = None):
    '''
    启动多个回测任务，来回测一组参数，这里共用一个engine，因此可以避免多次io\n

    @params 参数组
    @strategy_ref   策略引用信息，传入时在子进程内部导入策略类
    '''
    if strategy_ref is not None:
        strategy_type = load_strategy(strategy_ref)

    is_yaml = True
    fname = "./logcfg_tpl.yaml"
    if not os.path.exists(fname):
        is_yaml = True
        fname = "./logcfg_tpl.json"

    print(f"{gpName} 共有{len(params)}组参数，开始回测...")

    if not os.path.exists(fname):
        content = json.dumps(build_default_log_cfg())
    else:
        f = open(fname, "r")
        content =f.read()
        f.close()
        content = content.replace("$NAME$", gpName)
        if is_yaml:
            content = json.dumps(yaml.full_load(content))

    engine = None
    engine_ready = False
    try:
        engine = WtBtEngine(eType=EngineType.ET_CTA, logCfg=content, isFile=False)
        # 配置类型的参数相对固定
        if env_params["iscfgfile"]:
            engine.init(env_params["deps_dir"], env_params["cfgfile"], 
                env_params["deps_files"]["commfile"], env_params["deps_files"]["contractfile"],
                env_params["deps_files"]["sessionfile"], env_params["deps_files"]["holidayfile"],
                env_params["deps_files"]["hotfile"], env_params["deps_files"]["secondfile"])
        else:
            engine.init_with_config(env_params["deps_dir"], env_params["cfgfile"],
                env_params["deps_files"]["commfile"], env_params["deps_files"]["contractfile"],
                env_params["deps_files"]["sessionfile"], env_params["deps_files"]["holidayfile"],
                env_params["deps_files"]["hotfile"], env_params["deps_files"]["secondfile"])
        engine.configBTStorage(mode=env_params["storage_type"], path=env_params["storage_path"], storage=env_params["storage"])
        engine_ready = True
        # 遍历参数组
        total = len(params)
        cnt = 0
        for param in params:
            cnt += 1
            print(f"{gpName} 正在回测{cnt}/{total}")
            name = param["name"]
            
            engine.configBacktest(param["start_time"], param["end_time"])
            time_range = (param["start_time"], param["end_time"])
            # 去掉多余的参数
            param.pop("start_time")
            param.pop("end_time")
            if cpp_stra_module is not None:
                param.pop("name")
                engine.setExternalCtaStrategy(name, cpp_stra_module, cpp_stra_type, param)
            else:
                straInfo = strategy_type(**param)
                engine.set_cta_strategy(straInfo)
            engine.commitBTConfig()
            engine.run_backtest()
            ayalyze_result(name, time_range, param, capital, rf, period)
            counter.value += 1
    finally:
        # 子进程内部初始化的原生引擎由子进程自己释放，异常时也要释放
        if engine_ready and engine is not None:
            engine.release_backtest()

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

class WtCtaOptimizer:
    '''
    参数优化器\n
    主要用于做策略参数优化的
    '''
    def __init__(self, worker_num:int = 8, notifier:OptimizeNotifier = None):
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
        self.cpp_stra_type = None

        self.notifier = notifier        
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

    def config_backtest_env(self, deps_dir:str, 
        cfgfile:str="configbt.yaml", 
        storage_type:str="csv", 
        storage_path:str = None, 
        storage:dict = None,
        commfile:str = None, 
        contractfile:str = None,
        sessionfile:str = None,
        holidayfile:str= None,
        hotfile:str = None,
        secondfile:str = None,
        iscfgfile:bool = True):
        '''
        配置回测环境\n

        @deps_dir   依赖文件目录\n
        @cfgfile    配置文件名\n
        @storage_type   存储类型，csv/bin等\n
        @storage_path   存储路径
        '''
        self.env_params["deps_dir"] = deps_dir
        self.env_params["deps_files"] = {
            "commfile":commfile,
            "contractfile":contractfile,
            "sessionfile":sessionfile,
            "holidayfile":holidayfile,
            "hotfile":hotfile,
            "secondfile":secondfile
        }
        
        self.env_params["cfgfile"] = cfgfile
        self.env_params["iscfgfile"] = iscfgfile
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

    def __gen_tasks__(self, markerfile:str = "strategies.json", order_by_field:str=""):
        '''
        生成回测任务
        '''
        param_names = self.mutable_params.keys()
        if order_by_field != "" and order_by_field in param_names:
            param_names = [order_by_field] + param_names.remove(order_by_field)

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
                straName += f"_{start_time}_{end_time}"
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

    def __stop_worker__(self, task):
        '''
        终止一个还在运行的子进程并回收，已经结束的进程只做join\n

        @task   子进程
        '''
        try:
            if task.is_alive():
                task.terminate()
        except Exception:
            pass
        task.join(10)
        if task.is_alive():
            # 子进程卡在原生库内部时terminate可能不生效，兜底强杀
            try:
                task.kill()
            except Exception:
                pass
            task.join()

    def __wait_workers__(self, processes:list, total_size:int, stime):
        '''
        等待所有子进程结束，并收集异常退出的子进程信息\n
        只要有子进程异常退出就立即终止其余还在运行的子进程（fail-fast），
        然后把所有进程join掉，由调用方统一清理Manager并抛出异常\n

        @processes      子进程列表
        @total_size     参数组总数
        @stime          开始时间
        '''
        failures = list()
        running = list(processes)
        try:
            while len(running) > 0:
                for task in list(running):
                    if not task.is_alive():
                        running.remove(task)
                        task.join()
                        if task.exitcode != 0:
                            failures.append((task.name, task.exitcode))
                            print(f"{task.name} 异常退出，exitcode={task.exitcode}")
                        else:
                            print(f"{task.name} 结束工作了(剩余{len(running)})")

                if len(failures) > 0:
                    # fail-fast：其余任务已经没有必要继续跑，立即终止并回收
                    for task in list(running):
                        print(f"{task.name} 因其他任务失败被终止")
                        self.__stop_worker__(task)
                        running.remove(task)
                    break

                if self.notifier is not None:
                    elapse = datetime.datetime.now() - stime
                    done = self.counter.value
                    self.notifier.on_state(total_size, done, done*100/total_size, int(elapse.total_seconds()*1000))
                if len(running) > 0:
                    time.sleep(0.5)
        finally:
            # 出现其他异常（例如notifier抛错）时同样要终止并回收所有子进程
            for task in list(running):
                self.__stop_worker__(task)

        return failures

    def go(self, order_by_field:str = "", out_marker_file:str = "strategies.json", out_summary_file:str = "total_summary.csv", capital = 5000000, rf = 0, period = 240):
        '''
        启动优化器\n
        @order_by_field     参数排序字段
        @markerfile         标记文件名，回测完成以后分析会用到
        '''
        # worker_num不合法时直接给出清晰的错误，避免后面除零
        if self.worker_num <= 0:
            raise ValueError(f"worker_num必须为正整数，当前值为{self.worker_num}")

        self.tasks = self.__gen_tasks__(out_marker_file, order_by_field)
        if self.notifier is not None:
            self.notifier.on_start(len(self.tasks))

        stime = datetime.datetime.now()
        total_size = len(self.tasks)
        # 只有真正有参数组的工作进程才会被创建，避免空任务进程白初始化原生引擎
        batches = build_worker_batches(total_size, self.worker_num)
        # 显式使用spawn上下文，不依赖进程的全局默认启动方式
        mp_context = get_optimizer_mp_context()
        manager = mp_context.Manager()
        processes = list()
        try:
            self.counter = manager.Value(ctypes.c_int, 0)
            errors = manager.list()
            fromIdx = 0
            for i, thisCnt in enumerate(batches):
                work_name = f"Worker[{i + 1}]"

                params = self.tasks[fromIdx: fromIdx + thisCnt]
                # payload中只放可pickle的配置，策略类转换成模块引用由子进程自行导入
                payload = build_task_group_payload(self.env_params, work_name, params, self.counter,
                    capital = capital, rf = rf, period = period, strategy_type = self.strategy_type,
                    cpp_stra_module = self.cpp_stra_module, cpp_stra_type = self.cpp_stra_type, errors = errors)
                p = mp_context.Process(target=run_task_group, args=(payload,), name=work_name)
                p.start()
                print(f"{work_name} 开始工作")
                processes.append(p)

                fromIdx += thisCnt

            failures = self.__wait_workers__(processes, total_size, stime)
            if len(failures) > 0:
                msg = "参数优化任务执行失败: " + ", ".join([f"{name}异常退出(exitcode={code})" for name, code in failures])
                details = [str(item) for item in errors]
                if len(details) > 0:
                    msg += "\n" + "\n".join(details)
                raise RuntimeError(msg)
        finally:
            # 无论成功失败，都要回收子进程并关闭Manager
            for task in processes:
                self.__stop_worker__(task)
            try:
                manager.shutdown()
            except Exception:
                traceback.print_exc()

        #开始汇总回测结果
        f = open(out_marker_file, "r")
        content = f.read()
        f.close()

        obj_stras = json.loads(content)
        total_summary = list()
        for straName in obj_stras:
            filename = f"./outputs_bt/{straName}/summary.json"
            if not os.path.exists(filename):
                print(f"{filename}不存在，请检查数据")
                continue
                
            f = open(filename, "r")
            content = f.read()
            f.close()
            obj_summary = json.loads(content)
            total_summary.append(obj_summary)

        df_summary = df(total_summary)
        # df_summary = df_summary.drop(labels=["name"], axis='columns')
        df_summary.to_csv(out_summary_file, encoding='utf-8-sig')

        if self.notifier is not None:
            elapse = datetime.datetime.now() - stime
            self.notifier.on_stop(total_size, elapse.total_seconds()*1000) 

    def analyze(self, out_marker_file:str = "strategies.json", out_summary_file:str = "total_summary.csv"):
        #开始汇总回测结果
        f = open(out_marker_file, "r")
        content = f.read()
        f.close()

        total_summary = list()
        obj_stras = json.loads(content)
        for straName in obj_stras:
            params = obj_stras[straName]
            filename = f"./outputs_bt/{straName}/summary.json"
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
                analyst.add_strategy(straname, folder=f"./outputs_bt/{straname}/", init_capital=init_capital, rf=rf, annual_trading_days=annual_trading_days)
                analyst.run()
            except:
                pass