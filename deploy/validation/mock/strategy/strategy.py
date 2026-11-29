# -*- coding: utf-8 -*-
"""验收专用最小 CTA 策略（只读挂载进 cta 容器，不进入生产镜像）。"""
from wtpy.StrategyDefs import BaseCtaStrategy


class ValStrategy(BaseCtaStrategy):
    def __init__(self, name="val", code="CFFEX.IF.HOT", period="m5", barCnt=50):
        super().__init__(name=name)
        self.__code__ = code
        self.__period__ = period
        self.__bar_cnt__ = barCnt

    def on_init(self, context):
        context.stra_prepare_bars(self.__code__, self.__period__, self.__bar_cnt__)

    def on_calculate(self, context):
        bars = context.stra_get_bars(self.__code__, self.__period__, self.__bar_cnt__)
        closes = getattr(bars, "closes", None)
        if closes is None or len(closes) < 6:
            return
        fast = sum(closes[-5:]) / 5.0
        slow = sum(closes[-20:]) / min(20, len(closes))
        pos = context.stra_get_position(self.__code__)
        if fast > slow and pos <= 0:
            context.stra_enter_long(self.__code__, 1, "val-long")
        elif fast < slow and pos >= 0:
            context.stra_enter_short(self.__code__, 1, "val-short")
