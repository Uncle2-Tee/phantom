import pytest

from quant import registry
from quant.indicators import RSI
from quant.models import Entry, Position
from quant.strategies.calebs import CalebsAnalysis

from helpers import bar


def wilder_rsi(closes, n):
    """Independent reference: textbook Wilder RSI."""
    out, ag, al = [], None, None
    for i, c in enumerate(closes):
        if i == 0:
            out.append(None)
            continue
        d = c - closes[i - 1]
        g, l = max(d, 0.0), max(-d, 0.0)
        if i < n:
            out.append(None)
            ag = (ag or 0.0) + g / n
            al = (al or 0.0) + l / n
            continue
        if i == n:
            ag, al = (ag or 0.0) + g / n, (al or 0.0) + l / n
        else:
            ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
        out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    return out


def feed(strategy, closes, wick=0.0005):
    for i, c in enumerate(closes):
        strategy.update(bar(i, c, c + wick, c - wick, c))


def test_rsi_matches_the_textbook_wilder_formula():
    closes = [1.1 + 0.0007 * ((i * 7) % 11 - 5) + 0.0001 * i for i in range(120)]
    ref, r = wilder_rsi(closes, 14), RSI(14)
    for c, want in zip(closes, ref):
        got = r.update(c)
        assert (got is None) == (want is None)
        if want is not None:
            assert got == pytest.approx(want, abs=1e-9)


def test_rsi_is_100_with_no_losses_and_low_in_a_falling_market():
    up, r = RSI(14), None
    for i in range(30):
        r = up.update(1.0 + i * 0.001)
    assert r == 100.0
    down = RSI(14)
    for i in range(30):
        r = down.update(2.0 - i * 0.001)
    assert r < 5


def test_buys_in_an_uptrend_with_the_eas_stop_and_target():
    s = CalebsAnalysis()
    feed(s, [1.10 + 0.0004 * i for i in range(400)])
    sig = s.signal(None)
    assert isinstance(sig, Entry) and sig.side == "buy" and sig.tag == "calebs_analysis" and not sig.reverse
    atr = s.atr.value
    assert sig.sl_dist == pytest.approx(1.5 * atr) and sig.tp_dist == pytest.approx(2.0 * 1.5 * atr)


def test_sells_in_a_downtrend():
    s = CalebsAnalysis()
    feed(s, [1.50 - 0.0004 * i for i in range(400)])
    sig = s.signal(None)
    assert isinstance(sig, Entry) and sig.side == "sell"


def test_stays_out_when_rsi_is_neutral_or_the_market_is_flat():
    s = CalebsAnalysis()
    feed(s, [1.10 + (0.0003 if i % 2 else -0.0003) for i in range(400)])
    assert s.signal(None) is None


def test_requires_the_close_to_be_beyond_the_fast_ema():
    s = CalebsAnalysis()
    feed(s, [1.10 + 0.0004 * i for i in range(399)])
    s.update(bar(399, 1.2, 1.2, 1.0, 1.05))       # a pullback candle: closes well below the fast EMA, trend still up
    assert s.fast.value > s.slow.value and s.bar.c < s.fast.value
    assert s.signal(None) is None


def test_only_one_position_at_a_time_and_no_flip_on_an_opposite_setup():
    s = CalebsAnalysis()
    feed(s, [1.10 + 0.0004 * i for i in range(400)])
    held = Position("buy", 1.26, 1.25, 1.29, 0)
    assert s.signal(held) is None
    assert s.signal(Position("sell", 1.26, 1.27, 1.23, 0)) is None


def test_not_ready_until_the_slowest_indicator_has_data():
    s = CalebsAnalysis()
    feed(s, [1.10 + 0.0004 * i for i in range(150)])      # the slow EMA needs 200 bars
    assert s.signal(None) is None


def test_validation_and_catalog_entry():
    with pytest.raises(ValueError, match="slow EMA must be longer"):
        CalebsAnalysis(fast_ema=50, slow_ema=50)
    with pytest.raises(ValueError, match="between"):
        registry.validate("calebs_analysis", {"rr": 0})
    clean = registry.validate("calebs_analysis", {})
    assert clean["fast_ema"] == 50 and clean["slow_ema"] == 200 and clean["sl_atr"] == 1.5 and clean["rr"] == 2.0
    cat = {c["name"]: c for c in registry.catalog()}["calebs_analysis"]
    assert cat["title"] == "Caleb's Analysis" and cat["fidelity"] == "port"
    assert CalebsAnalysis().warmup == 620
