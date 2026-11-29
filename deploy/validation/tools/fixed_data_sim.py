#!/usr/bin/env python3
"""固定数据 CTA 模拟：用仓库内 demos/storage 的确定性 CSV 行情跑一次回测。

为什么这样算"禁止真实订单":
  * 使用 WtBtEngine(ET_CTA) + env.mocker=cta，柜台侧由本地 mocker 实现，没有任何报单通道；
  * 容器由 compose 覆盖层强制 network_mode: none，进程内也主动探测一次外连以留证据；
  * 不使用 TraderMocker / ParserMocker（镜像里没有这两个 .so），也不接 CTP/XTP/USTP。

输出 JSON: label / python / trades_sha256 / trade_rows / funds_sha256 / egress_blocked / status
退出码: 0 成功 / 1 失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sys
import traceback

COMMON_DIR = (os.environ.get("VAL_SIM_COMMON_DIR") or os.environ.get("WTPY_COMMON_DIR")
              or "/opt/wtpy/src/demos/common")
STORAGE_DIR = (os.environ.get("VAL_SIM_DATA_DIR") or os.environ.get("WTPY_SIM_DATA_DIR")
                or "/opt/wtpy/src/demos/storage")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_output(outdir, name):
    for root, _dirs, files in os.walk(outdir):
        if name in files:
            return os.path.join(root, name)
    return None


def egress_probe():
    """尝试一次外连；在 network_mode:none 下必须失败。"""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=2):
                return {"egress_blocked": False, "reached": f"{host}:{port}"}
        except OSError:
            continue
    return {"egress_blocked": True}


def build_strategy():
    from wtpy.StrategyDefs import BaseCtaStrategy

    class ValFixedDataStrategy(BaseCtaStrategy):
        """完全本地、确定性的双均线式策略：仅用于产生可复现的成交记录。"""

        def __init__(self, name, code, period="m5", barCnt=50):
            super().__init__(name=name)
            self.__code__ = code
            self.__period__ = period
            self.__bar_cnt__ = barCnt

        def on_init(self):
            self.__ctx__.stra_prepare_bars(self.__code__, self.__period__, self.__bar_cnt__)

        def on_calculate(self, do_action=0):
            bars = self.__ctx__.stra_get_bars(self.__code__, self.__period__, self.__bar_cnt__)
            closes = bars.closes if bars is not None else None
            if closes is None or len(closes) < 6:
                return
            fast = sum(closes[-5:]) / 5.0
            slow = sum(closes[-20:]) / min(20, len(closes))
            pos = self.__ctx__.stra_get_position(self.__code__)
            if fast > slow and pos <= 0:
                if pos < 0:
                    self.__ctx__.stra_exit_short(self.__code__, 1, "val-flip")
                self.__ctx__.stra_enter_long(self.__code__, 1, "val-long")
            elif fast < slow and pos >= 0:
                if pos > 0:
                    self.__ctx__.stra_exit_long(self.__code__, 1, "val-flip")
                self.__ctx__.stra_enter_short(self.__code__, 1, "val-short")

        def on_backtest_end(self):
            pass

    return ValFixedDataStrategy


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="a")
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--contract", default=os.environ.get("VAL_SIM_CONTRACT", "CFFEX.IF.HOT"))
    ap.add_argument("--stime", type=int, default=int(os.environ.get("VAL_SIM_STIME", "201909100930")))
    ap.add_argument("--etime", type=int, default=int(os.environ.get("VAL_SIM_ETIME", "201909181500")))
    args = ap.parse_args(argv)

    outdir = args.outdir or os.path.join("/tmp", f"val-sim-{args.label}")
    os.makedirs(outdir, exist_ok=True)
    report = {
        "label": args.label,
        "python": sys.version.split()[0],
        "common_dir": COMMON_DIR,
        "storage_dir": STORAGE_DIR,
        "contract": args.contract,
        "stime": args.stime,
        "etime": args.etime,
        "outdir": outdir,
    }
    report.update(egress_probe())

    try:
        import wtpy
        from wtpy import EngineType, WtBtEngine

        report["wtpy_version"] = getattr(wtpy, "__version__", "unknown")

        # 不落盘 logcfgbt.yaml：isFile=False + JSON 字符串
        logcfg = json.dumps({"root": {"level": "info", "sinks": []}})
        engine = WtBtEngine(eType=EngineType.ET_CTA, logCfg=logcfg, isFile=False, outDir=outdir)
        try:
            engine.init_with_config(
                COMMON_DIR,
                {
                    "replayer": {"mode": "csv", "path": STORAGE_DIR, "basefiles": {}},
                    "env": {"mocker": "cta"},
                },
                "commodities.json",
                "contracts.json",
                "sessions.json",
                "holidays.json",
                "hots.json",
            )
            engine.configBTStorage(mode="csv", path=STORAGE_DIR, storage=None)
            engine.configBacktest(args.stime, args.etime)

            stra_cls = build_strategy()
            stra = stra_cls(
                name=f"val_fixed_{args.label}", code=args.contract, period="m5", barCnt=200
            )
            engine.set_cta_strategy(stra)
            engine.commitBTConfig()
            engine.run_backtest()
        finally:
            engine.release_backtest()

        trades = find_output(outdir, "trades.csv")
        funds = find_output(outdir, "funds.csv")
        if trades is None:
            report["status"] = "no_trades_file"
            report["ok"] = False
        else:
            report["trades_path"] = trades
            report["trades_sha256"] = sha256_file(trades)
            report["trade_rows"] = sum(1 for _ in open(trades, encoding="utf-8", errors="replace")) - 1
            if funds:
                report["funds_sha256"] = sha256_file(funds)
            report["ok"] = True
            report["status"] = "ok"
    except Exception:  # noqa: BLE001
        report["ok"] = False
        report["status"] = "exception"
        report["traceback"] = traceback.format_exc()

    print(json.dumps(report, ensure_ascii=False))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())