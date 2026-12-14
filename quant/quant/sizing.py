import math

from .models import Instrument


def lots_for_risk(inst: Instrument, risk_money: float, sl_dist: float) -> float:
    """Largest lot size (rounded DOWN to the lot step) that loses at most `risk_money` if the stop is hit.
    Returns 0.0 when even the minimum lot would risk more than allowed: we skip the trade rather than over-risk."""
    if sl_dist <= 0 or risk_money <= 0:
        return 0.0
    loss_per_lot = sl_dist / inst.tick_size * inst.tick_value
    lots = math.floor(risk_money / loss_per_lot / inst.lot_step + 1e-9) * inst.lot_step
    lots = round(lots, 8)
    if lots < inst.min_lot - 1e-12:
        return 0.0
    return min(lots, inst.max_lot)
