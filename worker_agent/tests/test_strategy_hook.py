import os, sys

HERE = os.path.dirname(os.path.dirname(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "quant")]

from strategy import CloseIntent, NoopStrategy, OrderIntent, load_strategy


def test_no_strategy_means_monitor_only():
    s = load_strategy(None)
    assert isinstance(s, NoopStrategy) and s.on_tick(object()) == []
    assert isinstance(load_strategy({}), NoopStrategy)


def test_a_configured_strategy_loads_the_shared_live_runner_and_intents_are_the_quant_types():
    from quant.live import LiveStrategy
    from quant import models
    s = load_strategy({"name": "ema_cross", "symbol": "EURUSD", "timeframe": "M15", "params": {"fast": 12}, "risk_pct": 0.5})
    assert isinstance(s, LiveStrategy) and s.strategy.p.fast == 12
    assert OrderIntent is models.OrderIntent and CloseIntent is models.CloseIntent


def test_the_risk_gate_still_applies_to_strategy_orders():
    from risk import RiskSettings, check_order
    big = OrderIntent("EURUSD", "buy", 0.50, sl=1.0, tp=None)
    ok, why = check_order(big, 0, RiskSettings())             # default max_lot is 0.10: the account's own cap wins
    assert not ok and "max_lot" in why
    assert check_order(OrderIntent("EURUSD", "buy", 0.05, sl=1.0), 0, RiskSettings())[0]
    assert not check_order(OrderIntent("EURUSD", "buy", 0.05, sl=None), 0, RiskSettings())[0]   # no stop, no trade


def test_auto_mode_loads_the_live_runner_with_no_strategy_chosen_yet():
    from quant.live import LiveStrategy
    s = load_strategy({"mode": "auto", "name": "auto", "symbol": "EURUSD", "timeframe": "M15", "params": {}, "risk_pct": 0.5})
    assert isinstance(s, LiveStrategy) and s.auto and s.strategy is None      # it chooses from history once connected
