"""Strategy hook for the terminal process.

With no strategy configured for an account the bot only connects and monitors (it never trades). With one, the quant
package's LiveStrategy runs it: the same classes the backtester uses. Deploy the `quant/` folder next to this file.
"""
from quant.models import CloseIntent, OrderIntent  # noqa: F401  (re-exported for terminal_worker)


class Strategy:
    def on_tick(self, ctx) -> list:
        """ctx.mt5, ctx.account, ctx.positions. Return OrderIntent / CloseIntent objects (or nothing)."""
        return []


class NoopStrategy(Strategy):
    """Connects and monitors, never trades. The default until a strategy is assigned to the account."""


def load_strategy(cfg: dict | None):
    if not cfg:
        return NoopStrategy()
    from quant.live import LiveStrategy
    return LiveStrategy(cfg)
