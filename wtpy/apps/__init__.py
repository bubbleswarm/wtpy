import importlib

from .WtBtAnalyst import WtBtAnalyst
from .WtCtaOptimizer import WtCtaOptimizer, OptimizeNotifier
from .WtHftOptimizer import WtHftOptimizer
from .WtCtaGAOptimizer import WtCtaGAOptimizer
from .WtCCLoader import WtCCLoader
from .WtHotPicker import WtHotPicker, WtCacheMonExchg, WtCacheMonSS, WtMailNotifier, WtCacheMon

# eltdx 行情接入（T02-T05）。导入这些模块不联网、不写盘、不要求安装 eltdx：
# EltdxParser 只在 worker 真正建连时才 import eltdx，F10 只在 CLI 动作里写库。
from .EltdxCommon import ELTDX_REQUIREMENT, EltdxConfigError, EltdxError
from .EltdxConfig import (
    EltdxParserConfig,
    EltdxStorage,
    backup_database,
    load_parser_config,
    restore_database,
)
from .EltdxDataLoader import EltdxDataLoader
from .EltdxParser import EltdxParser
from .eltdx_f10 import F10Store, verify_database

# 历史模块按需导入：包 __init__ 预先导入它会让 `python -m wtpy.apps.EltdxHistory`
# 触发 runpy 双导入告警（模块会被执行两次）。这三个名字与子模块名不冲突，
# 因此用 PEP 562 延迟求值即可；导入同样不联网、不写盘。
_ELTDX_HISTORY_EXPORTS = ("EltdxHistoryImporter", "dsb_path_for", "resolve_dsb_root")


def __getattr__(name):
    """按需求值历史模块的公开名字，首次访问后缓存进模块命名空间。"""
    if name not in _ELTDX_HISTORY_EXPORTS:
        raise AttributeError("module %r has no attribute %r" % (__name__, name))
    value = getattr(importlib.import_module(".EltdxHistory", __name__), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_ELTDX_HISTORY_EXPORTS))

__all__ = ["WtBtAnalyst","WtCtaOptimizer", "WtHftOptimizer", "WtHotPicker", 
        "WtCacheMonExchg", "WtCacheMonSS", "WtMailNotifier", "WtCacheMon", 
        "WtCCLoader","WtCtaGAOptimizer","OptimizeNotifier",
        "EltdxParser", "EltdxDataLoader", "EltdxHistoryImporter",
        "EltdxParserConfig", "EltdxStorage", "ELTDX_REQUIREMENT",
        "EltdxError", "EltdxConfigError",
        "load_parser_config", "backup_database", "restore_database",
        "dsb_path_for", "resolve_dsb_root",
        "F10Store", "verify_database"]