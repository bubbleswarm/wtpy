# -*- encoding: utf-8 -*-

import functools
import multiprocessing
import traceback
import time
import json
import yaml

import os
import math
import numpy as np
import pandas as pd
from pandas import DataFrame as df
from itertools import product
from random import random, choice

from deap import creator, base, tools, algorithms

from wtpy import WtBtEngine, EngineType
from wtpy.apps import WtBtAnalyst
from wtpy.apps.WtBtAnalyst import summary_analyze


def fmtNAN(val, defVal=0):
    if math.isnan(val):
        return defVal

    return val


class ParamInfo:
    '''
    参数信息类
    '''

    def __init__(self, name: str, start_val=None, end_val=None, step_val=None, ndigits=1, val_list: list = None):
        self.name = name  # 参数名
        self.start_val = start_val  # 起始值
        self.end_val = end_val  # 结束值
        self.step_val = step_val  # 变化步长
        self.ndigits = ndigits  # 小数位
        self.val_list = val_list  # 指定参数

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


creator.create("FitnessMax", base.Fitness, weights=(1.0,))
creator.create("Individual", list, fitness=creator.FitnessMax)


_SPAWN_CONTEXTS = {}


def _spawn_context():
    '''
    返回缓存的进程上下文\n

    默认使用spawn，只在本模块内取上下文，不修改全局的multiprocessing启动方式；
    可用环境变量WT_GA_START_METHOD切换（例如forkserver），便于跨启动方式验证
    '''
    method = (os.environ.get("WT_GA_START_METHOD") or "spawn").strip() or "spawn"
    context = _SPAWN_CONTEXTS.get(method)
    if context is None:
        context = multiprocessing.get_context(method)
        _SPAWN_CONTEXTS[method] = context
    return context


def _map_child_entry(func, item, conn):
    '''GA子进程入口：执行一次回测（一个进程只构造一次原生引擎），回传结果或异常'''
    try:
        try:
            value = func(item)
        except BaseException as error:
            try:
                conn.send(("error", error, traceback.format_exc()))
            except BaseException:
                pass
            raise
        else:
            try:
                conn.send(("result", value, ""))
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


def _receive_child_message(conn):
    '''阻塞读取子进程消息；子进程未回传就退出时返回EOF标记'''
    try:
        if not conn.poll(None):
            return ("eof", None)
        return ("message", conn.recv())
    except (EOFError, OSError):
        return ("eof", None)
    except Exception:
        return ("eof", None)


def _process_map(context, func, iterable, workers=1):
    '''
    显式子进程map：一个子进程只执行一次回测，结果顺序与输入一致\n

    Linux下同一个进程里第二次构造原生WtBtEngine会让进程异常退出（实测exitcode 11），
    因此这里不复用工作进程；子进程异常/未回传消息都会显式抛错，不会像Pool那样静默挂死
    '''
    items = list(iterable)
    total = len(items)
    results = [None] * total
    if total == 0:
        return results

    workers = max(1, min(int(workers or 1), total))
    pending = list(range(total))
    running = list()
    error = None
    try:
        while pending or running:
            while pending and len(running) < workers and error is None:
                index = pending.pop(0)
                parent_conn, child_conn = context.Pipe(duplex=False)
                proc = context.Process(target=_map_child_entry, args=(func, items[index], child_conn),
                                       name="wtpy-ga-worker")
                proc.start()
                child_conn.close()
                running.append((index, proc, parent_conn))

            if not running:
                break

            index, proc, conn = running.pop(0)
            status, message = _receive_child_message(conn)
            try:
                conn.close()
            except Exception:
                pass
            proc.join(5)

            if status == "message" and message is not None and message[0] == "result":
                results[index] = message[1]
                continue

            if status == "message" and message is not None and message[0] == "error":
                error = message[1]
                traceback_text = message[2] if len(message) > 2 else ""
                if traceback_text:
                    try:
                        error.add_note("子进程 traceback:\n%s" % (traceback_text,))
                    except AttributeError:  # pragma: no cover - Python 3.10及更早
                        pass
                break

            if status == "message" and message is not None:
                error = RuntimeError(str(message[1]))
            else:
                error = RuntimeError("遗传算法工作进程异常退出，exitcode=%s" % (proc.exitcode,))
            break
    finally:
        for index, proc, conn in running:
            try:
                conn.close()
            except Exception:
                pass
            if proc.is_alive():
                proc.terminate()
            proc.join(5)

    if error is not None:
        raise error
    return results


def _load_logcfg_template(strategy_name: str):
    '''读取日志配置模板，并把$NAME$替换成策略名'''
    is_yaml = True
    fname = "logcfg_tpl.yaml"
    if not os.path.exists(fname):
        is_yaml = True
        fname = "logcfg_tpl.json"

    f = open(fname, "r")
    content = f.read()
    f.close()

    content = content.replace("$NAME$", strategy_name)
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


def mutate_ga_individual(individual, settings, indpb):
    '''
    变异函数，模块级定义，spawn子进程可以按模块导入\n

    @individual 个体，实际为策略参数\n
    @settings   参数组合列表\n
    @indpb      变异概率
    '''
    size = min(len(individual), len(settings))
    for i in range(size):
        if random() < indpb:
            individual[i] = settings[i]
    return individual,


def build_evaluate_context(optimizer, start_time=None, end_time=None, cache_dict=None,
                           capital=5000000, rf=0, period=240):
    '''
    生成适应度函数上下文\n

    上下文只包含可pickle的数据，不包含优化器实例和绑定方法，
    因此可以在spawn子进程中重建并执行回测\n

    @optimizer  优化器实例，只读取其配置\n
    @start_time 回测开始时间\n
    @end_time   回测结束时间\n
    @cache_dict 结果缓存，可以是Manager().dict()的代理
    '''
    env_params = dict(getattr(optimizer, "env_params", {}) or {})
    time_ranges = env_params.get("time_ranges") or []

    if start_time is None and time_ranges:
        start_time = time_ranges[0][0]
    if end_time is None and time_ranges:
        end_time = time_ranges[0][1]

    return {
        "deps_dir": env_params.get("deps_dir"),
        "cfgfile": env_params.get("cfgfile", "configbt.yaml"),
        "storage_type": env_params.get("storage_type", "csv"),
        "storage_path": env_params.get("storage_path"),
        "storage": env_params.get("storage"),
        "start_time": start_time,
        "end_time": end_time,
        "capital": capital,
        "rf": rf,
        "period": period,
        "strategy_type": getattr(optimizer, "strategy_type", None),
        "cpp_stra_module": getattr(optimizer, "cpp_stra_module", None),
        "cpp_stra_type": getattr(optimizer, "cpp_stra_type", None),
        "name_prefix": getattr(optimizer, "name_prefix", ""),
        "fixed_params": dict(getattr(optimizer, "fixed_params", {}) or {}),
        "optimizing_target": getattr(optimizer, "optimizing_target", "胜率"),
        "optimizing_target_func": getattr(optimizer, "optimizing_target_func", None),
        "cache_dict": cache_dict,
    }


def evaluate_params(context, params):
    '''
    适应度函数，模块级定义，spawn子进程可以按模块导入\n

    @context 由build_evaluate_context生成的上下文\n
    @params  参数组合
    '''
    # 参数传递可能出现异常
    # 比如[(k1, 0.1), (k2, 0.1)]可能在编码出新的参数组时变为[[(k1, 0.1), (k2, 0.2)], (k2, 0.3)]的情况
    tmp_params = dict()

    temp = []
    [[temp.append(jj) for jj in ii] if isinstance(ii, list) else temp.append(ii) for ii in params]
    names = [itm[0] for itm in temp]
    names1 = list({}.fromkeys(names).keys())
    if len(names1) < len(names):
        indexes = [names.index(ii) for ii in names1]
        temp = [temp[i] for i in indexes]

    if len(temp) < 1:
        print(f"Empty parameters: {params}")
        return 0,

    for cell in temp:
        tmp_params[cell[0]] = cell[1]

    start_time = context["start_time"]
    end_time = context["end_time"]

    # strategy name
    strName = [context.get("name_prefix", "")[:-1]]
    [strName.extend([key, tmp_params[key]]) for key in tmp_params.keys()]
    strName.extend([start_time, end_time])
    strName = [str(item) for item in strName]
    strName = "_".join(strName)

    content = _load_logcfg_template(strName)

    engine = WtBtEngine(eType=EngineType.ET_CTA, logCfg=content, isFile=False)
    try:
        engine.init(context["deps_dir"], context["cfgfile"])
        print(f'engine initialized with strategy {strName}...')
        engine.configBacktest(int(start_time), int(end_time))
        engine.configBTStorage(mode=context["storage_type"], path=context["storage_path"],
                               storage=context["storage"])

        tmp_params["name"] = strName
        tmp_params.update(context.get("fixed_params") or {})

        if context.get("cpp_stra_module") is not None:
            tmp_params.pop("name")
            engine.setExternalCtaStrategy(strName, context.get("cpp_stra_module"),
                                          context.get("cpp_stra_type"), tmp_params)
        else:
            straInfo = context["strategy_type"](**tmp_params)
            engine.set_cta_strategy(straInfo)

        engine.commitBTConfig()
        engine.run_backtest()
    except BaseException:
        _release_engine_quietly(engine)
        raise
    else:
        engine.release_backtest()

    time_range = (int(start_time), int(end_time))
    summary = analyze_cta_result(strName, time_range, tmp_params, context.get("capital", 5000000),
                                 context.get("rf", 0), context.get("period", 240))

    target_func = context.get("optimizing_target_func")
    if target_func:
        result = target_func(summary)  # tuple类型
    else:
        result = summary[context["optimizing_target"]],

    cache_dict = context.get("cache_dict")
    if cache_dict is not None:  # 缓存结果
        tmp_params.update({context["optimizing_target"]: result[0]})
        cache_dict[strName] = tmp_params

    return result


def analyze_cta_result(strName: str, time_range: tuple, params: dict, capital=5000000, rf=0, period=240):
    '''
    回测结果分析，模块级定义，spawn子进程可以按模块导入\n

    分析逻辑本身不依赖优化器状态，这里复用WtCtaGAOptimizer上的实现
    '''
    analyzer = WtCtaGAOptimizer.__new__(WtCtaGAOptimizer)
    return analyzer.__ayalyze_result__(strName, time_range, params, capital, rf, period)


class WtCtaGAOptimizer:
    '''
    参数优化器\n
    主要用于做策略参数优化的
    '''

    def __init__(self, worker_num: int = 2, MU: int = 80, population_size: int = 100, ngen_size: int = 20,
                 cx_prb: float = 0.9, mut_prb: float = 0.1):
        '''
        构造函数\n

        @worker_num 工作进程个数，默认为2，可以根据CPU核心数设置，由于计算回测值是从文件里读取，因此进程过多可能会出现冲突\n
        @MU        每一代选择的个体数\n
        @population_size 种群数\n
        @ngen_size 进化代数\n
        @cx_prb    交叉概率\n
        @mut_prb   变异概率
        '''
        self.worker_num = worker_num
        self.running_worker = 0
        self.mutable_params = dict()
        self.fixed_params = dict()
        self.env_params = dict()

        # 遗传算法优化参数设置
        self.optimizing_target = "胜率"
        self.optimizing_target_func = None  # 适应度函数，原则上要求为非负

        self.population_size = population_size  # 种群数
        self.ngen_size = ngen_size  # 进化代数，即优化迭代次数，根据population_size大小设定
        self.MU = MU  # 每一代选择的个体数，可以取个体数的0.8倍
        self.lambda_ = self.population_size  # 下一代产生的个体数
        self.cx_prb = cx_prb  # 建议取0.4~0.99之间
        self.mut_prb = mut_prb  # 建议取0.0001~0.1之间

        self.cpp_stra_module = None

        # 缓存中间结果：Manager等到真正使用的时候再创建，避免优化器没被使用就泄漏一个进程
        self._manager = None
        self._cache_dict = None
        self._cache_owned = False  # Manager是否由本实例创建，外部传入的缓存不归本实例关闭
        self._external_cache = False  # 缓存字典是否由用户外部传入
        self._cache_live = False  # 当前_cache_dict是否是可以被spawn子进程写入的共享缓存

    @property
    def cache_dict(self):
        '''
        缓存中间结果\n

        go()结束后这里返回本轮的结果快照（普通dict，读取不会新建Manager）；
        需要被spawn子进程共享写入时，内部路径会用_shared_cache()从快照重建Manager
        '''
        if self._cache_dict is None:
            self._shared_cache()
        return self._cache_dict

    def _shared_cache(self):
        '''
        返回可被spawn子进程共享写入的缓存\n

        当前缓存不是有效的共享缓存（例如go()留下的普通dict快照）时，
        从快照重建自建的Manager并灌入已有结果，保证子进程写入落在同一个proxy上；
        已经是有效共享缓存或外部缓存时直接复用，不会重复转换
        '''
        if self._cache_dict is not None and self._cache_live:
            return self._cache_dict

        snapshot = self._cache_dict if isinstance(self._cache_dict, dict) else None

        self._manager = _spawn_context().Manager()
        self._cache_dict = self._manager.dict()
        self._cache_owned = True
        self._external_cache = False
        self._cache_live = True
        if snapshot:
            for key, value in snapshot.items():
                self._cache_dict[key] = value
        return self._cache_dict

    @cache_dict.setter
    def cache_dict(self, value):
        self._cache_dict = value
        self._cache_owned = False  # 外部缓存，close()不能关闭它
        self._external_cache = True
        self._cache_live = True

    def _cache_values(self):
        '''读取缓存内容：共享proxy或go()留下的普通dict快照都能读，读取不会新建Manager'''
        cache = self._cache_dict
        if cache is None:
            return []
        return list(cache.values())

    def close(self):
        '''释放缓存dict背后的Manager进程，可以重复调用'''
        if not self._cache_owned:  # 外部传入的缓存字典不归本实例管理
            return

        manager = self._manager
        self._manager = None
        self._cache_dict = None
        self._cache_owned = False
        self._cache_live = False
        if manager is not None:
            try:
                manager.shutdown()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False

    def add_mutable_param(self, name: str, start_val, end_val, step_val, ndigits=1):
        '''
        添加可变参数\n

        @name       参数名\n
        @start_val  起始值\n
        @end_val    结束值\n
        @step_val   步长\n
        @ndigits    小数位
        '''
        self.mutable_params[name] = ParamInfo(name=name, start_val=start_val, end_val=end_val, step_val=step_val,
                                              ndigits=ndigits)

    def add_listed_param(self, name: str, val_list: list):
        '''
        添加限定范围的可变参数\n

        @name       参数名\n
        @val_list   参数值列表
        '''
        self.mutable_params[name] = ParamInfo(name=name, val_list=val_list)

    def add_fixed_param(self, name: str, val):
        '''
        添加固定参数\n

        @name       参数名\n
        @val        值\n
        '''
        self.fixed_params[name] = val

    def generate_settings(self):
        ''' 生成优化参数组合 '''
        # 参数名列表
        name_list = self.mutable_params.keys()

        param_list = []
        for name in name_list:
            paramInfo = self.mutable_params[name]
            values = paramInfo.gen_array()
            param_list.append(values)

        # 使用迭代工具产生参数对组合
        products = list(product(*param_list))

        # 把参数对组合打包到字典列表里
        settings = []
        [settings.append(dict(zip(name_list, p))) for p in products]
        return settings

    def set_optimizing_target(self, target: str):
        ''' 设置优化目标名称，可从summary中已有数据中选取优化目标 '''
        self.optimizing_target = target

    def set_optimizing_func(self, calculator, target_name: str = None):
        ''' 根据summary数据自定义优化目标值 '''
        self.optimizing_target_func = calculator

        if target_name is None:
            target_name = "适应值"

        self.set_optimizing_target(target_name)

    def mututate_individual(self, individual, indpb):
        """
        变异函数
        :param individual: 个体，实际为策略参数
        :param indpb: 变异概率
        :return: 变异后的个体
        """
        param_list = self.generate_settings()
        settings = [list(item.items()) for item in param_list]
        return mutate_ga_individual(individual, settings, indpb)

    def _build_evaluate_context(self, start_time, end_time, cache_dict=None, capital=5000000, rf=0, period=240):
        '''构造适应度函数上下文，spawn子进程只依赖该上下文执行回测'''
        if cache_dict is None:
            # 写路径必须是共享缓存：go()之后的快照会在这里被重建为自建Manager
            cache_dict = self._shared_cache()
        return build_evaluate_context(self, start_time, end_time, cache_dict, capital, rf, period)

    def evaluate_func(self, start_time, end_time, cache_dict: dict, params, capital = 5000000, rf = 0, period = 240):
        '''
        适应度函数（进程内兼容接口）\n

        具体实现复用模块级的evaluate_params，这样spawn子进程可以按模块导入调用
        '''
        context = self._build_evaluate_context(start_time, end_time, cache_dict, capital, rf, period)
        return evaluate_params(context, params)

    def set_strategy(self, typeName: type, name_prefix: str):
        '''
        设置策略\n

        @typeName       策略类名\n
        @name_prefix    命名前缀，用于自动命名用，一般为格式为"前缀_参数1名_参数1值_参数2名_参数2值"
        '''
        self.strategy_type = typeName
        self.name_prefix = name_prefix
        return

    def set_cpp_strategy(self, module: str, type_name: type, name_prefix: str):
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

    def config_backtest_env(self, deps_dir: str, cfgfile: str = "configbt.yaml", storage_type: str = "csv",
                            storage_path: str = None, storage: dict = None):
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

    def config_backtest_time(self, start_time: int, end_time: int):
        '''
        配置回测时间，可多次调用配置多个回测时间区间\n

        @start_time 开始时间，精确到分钟，格式如201909100930\n
        @end_time   结束时间，精确到分钟，格式如201909100930
        '''
        if "time_ranges" not in self.env_params:
            self.env_params["time_ranges"] = []

        self.env_params["time_ranges"].append([start_time, end_time])

    def gen_params(self, markerfile: str = "strategies.json"):
        '''
        生成回测任务
        '''
        # name_list = self.mutable_params.keys()

        param_list = self.generate_settings()

        stra_names = dict()
        time_range = self.env_params["time_ranges"]

        start_time = time_range[0][0]
        end_time = time_range[0][1]
        for setting in param_list:
            # 每组参数都复制一份固定参数，避免标记文件里所有组共享同一个dict
            thisGrp = self.fixed_params.copy()
            straName = self.name_prefix
            temp_setting = []
            [temp_setting.extend([key, setting[key]]) for key in setting.keys()]
            temp_setting.extend([start_time, end_time])
            straName += "_".join([str(i) for i in temp_setting])
            thisGrp["name"] = straName
            thisGrp["start_time"] = start_time
            thisGrp["end_time"] = end_time
            stra_names[straName] = thisGrp

        param_group = {"start_time": start_time, "end_time": end_time}

        # 将每一组参数和对应的策略ID落地到文件中，方便后续的分析
        f = open(markerfile, "w")
        f.write(json.dumps(obj=stra_names, sort_keys=True, indent=4))
        f.close()
        return param_group

    def __ayalyze_result__(self, strName: str, time_range: tuple, params: dict, capital = 5000000, rf = 0, period = 240):
        folder = "./outputs_bt/%s/" % (strName)

        try:
            df_closes = pd.read_csv(folder + "closes.csv", engine="python")
            df_funds = pd.read_csv(folder + "funds.csv", engine="python")
        except Exception as e:  # 如果读取csv文件出现异常，则按文本格式读取
            df_closes = read_closes(folder + "closes.csv")
            df_funds = read_funds(folder + "funds.csv")

        df_wins = df_closes[df_closes["profit"] > 0]
        df_loses = df_closes[df_closes["profit"] <= 0]

        ay_WinnerBarCnts = df_wins["closebarno"] - df_wins["openbarno"]
        ay_LoserBarCnts = df_loses["closebarno"] - df_loses["openbarno"]

        total_winbarcnts = ay_WinnerBarCnts.sum()
        total_losebarcnts = ay_LoserBarCnts.sum()

        total_fee = df_funds.iloc[-1]["fee"]

        totaltimes = len(df_closes)  # 总交易次数
        wintimes = len(df_wins)  # 盈利次数
        losetimes = len(df_loses)  # 亏损次数
        winamout = df_wins["profit"].sum()  # 毛盈利
        loseamount = df_loses["profit"].sum()  # 毛亏损
        trdnetprofit = winamout + loseamount  # 交易净盈亏
        accnetprofit = trdnetprofit - total_fee  # 账户净盈亏
        winrate = wintimes / totaltimes if totaltimes > 0 else 0  # 胜率
        avgprof = trdnetprofit / totaltimes if totaltimes > 0 else 0  # 单次平均盈亏
        avgprof_win = winamout / wintimes if wintimes > 0 else 0  # 单次盈利均值
        avgprof_lose = loseamount / losetimes if losetimes > 0 else 0  # 单次亏损均值
        winloseratio = abs(avgprof_win / avgprof_lose) if avgprof_lose != 0 else "N/A"  # 单次盈亏均值比

        max_consecutive_wins = 0  # 最大连续盈利次数
        max_consecutive_loses = 0  # 最大连续亏损次数

        avg_bars_in_winner = total_winbarcnts / wintimes if wintimes > 0 else "N/A"
        avg_bars_in_loser = total_losebarcnts / losetimes if losetimes > 0 else "N/A"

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
        summary["交易净盈亏"] = float(trdnetprofit)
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

        f = open(folder + "summary.json", mode="w")
        f.write(json.dumps(obj=summary, indent=4))
        f.close()

        return summary

    def run_ga_optimizer(self, params: dict = None, capital = 5000000, rf = 0, period = 240):
        """ 执行GA优化 """
        # 遗传算法参数空间
        buffer = self.generate_settings()
        settings = [list(itm.items()) for itm in buffer]

        def generate_parameter():
            return choice(settings)

        # 适应度函数必须是模块级可导入的函数，不能是绑定方法，否则spawn子进程无法反序列化
        # cache_dict不显式传入：由_build_evaluate_context取_shared_cache()，
        # go()留下的快照会在这里被重建为自建Manager，子进程写入不会再丢
        context = self._build_evaluate_context(params["start_time"], params["end_time"],
                                               capital=capital, rf=rf, period=period)
        evaluator = functools.partial(evaluate_params, context)

        toolbox = base.Toolbox()
        toolbox.register("individual", tools.initIterate, creator.Individual, generate_parameter)
        toolbox.register("population", tools.initRepeat, list, toolbox.individual)

        toolbox.register("evaluate", evaluator)
        toolbox.register("mate", tools.cxTwoPoint)
        toolbox.register("mutate", mutate_ga_individual, settings=settings, indpb=0.05)
        toolbox.register("select", tools.selNSGA2)
        # seed(12555888)  # 固定随机数种子

        pop = toolbox.population(self.population_size)
        # hof = tools.ParetoFront()  # 非占优最优集
        hof = tools.HallOfFame(1)
        stats = tools.Statistics(lambda ind: ind.fitness.values)
        # stats.register("avg", np.mean, axis=0)
        # stats.register("std", np.std, axis=0)
        # stats.register("min", np.min, axis=0)
        stats.register("max", np.max, axis=0)

        # Run ga optimization
        print("*" * 50)
        print(f"开始执行遗传算法优化...")
        print(f"参数优化空间: {len(settings)}")
        print(f"每代族群总数: {self.population_size}")
        print(f"优良个体筛选数: {self.MU}")
        print(f"迭代次数: {self.ngen_size}")
        print(f"交叉几率: {self.cx_prb:.2%}")
        print(f"变异几率: {self.mut_prb:.2%}")

        # 用显式子进程执行适应度评估：一个子进程只构造一次原生引擎（Linux下二次构造会让进程退出），
        # 子进程异常/未回传消息会在_process_map里显式抛错，不会像进程池那样丢任务挂死
        context = _spawn_context()
        workers = max(1, int(self.worker_num or 1))
        toolbox.register("map", functools.partial(_process_map, context, workers=workers))  # 多进程优化

        begin = time.perf_counter()
        _, logbook = algorithms.eaMuPlusLambda(pop, toolbox, self.MU, self.lambda_, self.cx_prb, self.mut_prb,
                                               self.ngen_size, stats, verbose=False, halloffame=hof)

        end = time.perf_counter()
        print(f"算法优化完成，耗时: {end - begin: .2f} 秒")
        print("*" * 50)

        # # 处理结果
        # optimizing_value = [item['max'][0] for item in logbook]
        # optimizing_params = [{item[0]: item[1]} for item in hof[0]]
        # optimizing_params.append({f"{self.optimizing_target}": max(optimizing_value)})
        # return

    def go(self, out_marker_file: str = "strategies.json",
           out_summary_file: str = "total_summary.csv", capital = 5000000, rf = 0, period = 240):
        '''
        启动优化器\n
        @markerfile 标记文件名，回测完成以后分析会用到
        '''
        if not self._external_cache:
            # 丢弃上一轮go()留下的快照，本次重新创建共享缓存；
            # 若快照之后又被重建成了自建Manager，先回收它，避免重复转换泄漏
            if self._cache_owned:
                self.close()
            self._cache_dict = None
            self._manager = None
            self._cache_owned = False
            self._cache_live = False

        try:
            params = self.gen_params(out_marker_file)
            self.run_ga_optimizer(params, capital, rf, period)

            # 获取所有的值
            results = self._cache_values()
            header = list(results[0].keys())
            data = [list(itm.values()) for itm in results]
            df_results = pd.DataFrame(data, columns=header)
            df_results = df_results[["name", self.optimizing_target]]

            # 开始汇总回测结果
            f = open(out_marker_file, "r")
            content = f.read()
            f.close()

            obj_stras = json.loads(content)
            total_summary = list()
            for straName in obj_stras:
                filename = "./outputs_bt/%s/summary.json" % (straName)
                if not os.path.exists(filename):
                    # print("%s不存在，请检查数据" % (filename))
                    continue

                f = open(filename, "r")
                content = f.read()
                f.close()
                obj_summary = json.loads(content)
                total_summary.append(obj_summary)

            df_summary = df(total_summary)

            # 汇总结果
            if self.optimizing_target not in df_summary.columns.tolist():
                df_summary = pd.merge(df_summary, df_results, how="inner", on="name")
            else:
                df_summary = pd.merge(df_summary, df_results, how='inner', on=['name', self.optimizing_target])
            df_summary = df_summary.sort_values(by=self.optimizing_target, ascending=False)
            df_summary = df_summary.reset_index(drop=True)

            # df_summary = df_summary.drop(labels=["name"], axis='columns')
            df_summary.to_csv(out_summary_file, encoding='utf-8-sig', index=False)
            print(f'优化目标: {self.optimizing_target}, 优化最大值：{df_summary[self.optimizing_target].iloc[0]}')
        finally:
            # go() 是文档入口，自己创建的Manager必须在结束时shutdown（重复go会重新创建）；
            # 结果转成普通dict快照，go()之后调用analyze()仍能读到本轮结果
            snapshot = None
            if self._cache_owned:
                snapshot = dict(self._cache_dict or {})
            self.close()
            if snapshot is not None:
                self._cache_dict = snapshot
                self._cache_owned = False
                self._external_cache = False
                self._cache_live = False  # 快照只读，下次共享写入会从快照重建Manager

    def analyze(self, out_marker_file: str = "strategies.json", out_summary_file: str = "total_summary.csv", capital = 5000000, rf = 0, period = 240):
        # 获取所有的值（go()留下的快照也能读，且不会为了读取新建Manager）
        results = self._cache_values()
        header = list(results[0].keys())
        data = [list(itm.values()) for itm in results]
        df_results = pd.DataFrame(data, columns=header)
        df_results = df_results[["name", self.optimizing_target]]

        # 开始汇总回测结果
        f = open(out_marker_file, "r")
        content = f.read()
        f.close()

        total_summary = list()
        obj_stras = json.loads(content)
        for straName in obj_stras:
            params = obj_stras[straName]
            filename = "./outputs_bt/%s/summary.json" % (straName)
            if not os.path.exists(filename):
                # print("%s不存在，请检查数据" % (filename))
                continue

            time_range = (params["start_time"], params["end_time"])
            self.__ayalyze_result__(straName, time_range, params, capital, rf, period)

            f = open(filename, "r")
            content = f.read()
            f.close()
            obj_summary = json.loads(content)
            total_summary.append(obj_summary)

        df_summary = df(total_summary)

        # 汇总结果
        if self.optimizing_target in df_summary.columns.tolist():
            df_summary = pd.merge(df_summary, df_results, how="inner", on=["name", self.optimizing_target])
        else:
            df_summary = pd.merge(df_summary, df_results, how="inner", on="name")
        df_summary = df_summary.sort_values(by=self.optimizing_target, ascending=False)
        df_summary = df_summary.reset_index(drop=True)

        df_summary = df_summary.drop(labels=["name"], axis='columns')
        df_summary.to_csv(out_summary_file)

    def analyzer(self, out_marker_file: str = "strategies.json", init_capital=500000, rf=0.02, annual_trading_days=240):
        for straname in json.load(open(out_marker_file, mode='r')).keys():
            try:
                analyst = WtBtAnalyst()
                analyst.add_strategy(straname, folder="./outputs_bt/%s/" % straname, init_capital=init_capital, rf=rf,
                                     annual_trading_days=annual_trading_days)
                analyst.run()
            except:
                pass


# 按文本格式读取回测closes文件
def read_closes(file):
    lines = open(file, 'r').readlines()
    header = lines[0]
    data = lines[1:]
    header = header.strip('\n').split(',')
    data = [line.strip('\n').split(',') for line in data]

    df = pd.DataFrame(data, columns=header)
    df.iloc[:, [2, 4, 6, 7, 8, 9, 13, 14]] = df.iloc[:, [2, 4, 6, 7, 8, 9, 13, 14]].astype(np.int64)
    df.iloc[:, [3, 5, 10]] = df.iloc[:, [3, 5, 10]].astype(np.float64)
    return df


# 按文本格式读取funds文件
def read_funds(file):
    lines = open(file, 'r').readlines()
    header = lines[0]
    data = lines[1:]
    header = header.strip('\n').split(',')
    data = [line.strip('\n').split(',') for line in data]

    df = pd.DataFrame(data, columns=header)
    df.iloc[:, 0] = df.iloc[:, 0].astype(np.int64)
    df.iloc[:, 1:] = df.iloc[:, 1:].astype(np.float64)
    return df
