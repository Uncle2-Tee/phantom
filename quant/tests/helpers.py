from quant.models import Bar, Entry, Exit, preset
from quant.strategies.base import Strategy

T0 = 1_700_006_400            # 2023-11-15 00:00:00 UTC (start of a UTC day)
EUR = preset("EURUSD")        # tick_size 1e-5, tick_value 1.0 -> 1 lot, 0.0010 move = 100 USD


def bar(i, o, h, l, c, spread=0.0, **kw):
    return Bar(T0 + i * 900, o, h, l, c, v=100.0, spread=spread, **kw)


def flat(i, p=1.1000, spread=0.0):
    return bar(i, p, p + 0.0005, p - 0.0005, p, spread)


class Scripted(Strategy):
    """Plays back a fixed script: {bar_index: Entry|Exit|callable(pos)} (decided at that bar's close)."""
    name, params = "scripted", ()

    def __init__(self, script):
        super().__init__()
        self.script, self.i = script, -1

    def update(self, b):
        self.i += 1

    def signal(self, pos):
        a = self.script.get(self.i)
        return a(pos) if callable(a) else a


def buy(sl=0.0010, tp=0.0020, **kw):
    return Entry("buy", sl, tp, **kw)


def sell(sl=0.0010, tp=0.0020, **kw):
    return Entry("sell", sl, tp, **kw)
