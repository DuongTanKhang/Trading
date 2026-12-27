"""Read-only estimates for opt-in real-account research. No order methods."""
from types import SimpleNamespace


def research_limits(symbol):
    # Virtual research caps only. These values never authorize execution.
    profile={"verified":True,"volume":1.0,"max_loss_pct":0.5}
    return {"risk_profiles":{symbol:profile},"max_drawdown_pct":5,
            "max_daily_loss_pct":2,"max_daily_entries":5,"min_free_margin":0}


class ReadOnlyEstimator:
    """Expose only the two calculation methods to the sizing engine."""
    def __init__(self, reader):
        self._reader=reader

    @property
    def ORDER_TYPE_BUY(self):return self._reader._mt.ORDER_TYPE_BUY

    @property
    def ORDER_TYPE_SELL(self):return self._reader._mt.ORDER_TYPE_SELL

    def order_calc_profit(self,*args):
        return self._reader.calculate_profit(*args)

    def order_calc_margin(self,*args):
        return self._reader.calculate_margin(*args)


def research_account(account):
    # Explicitly copy only sizing fields. Never persist login or server.
    return SimpleNamespace(equity=getattr(account,"equity",None),margin_free=getattr(account,"margin_free",None),
                           currency=getattr(account,"currency",None))
