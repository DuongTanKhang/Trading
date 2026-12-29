"""Read-only estimates for opt-in real-account research. No order methods."""
from types import SimpleNamespace


def research_limits(symbol):
    # Versioned virtual research caps only. These values never authorize execution.
    return {"volume":0.1,"max_loss_pct":0.5,"max_spread_points":20,"max_tick_age_sec":10,
            "max_drawdown_pct":5,"max_daily_loss_pct":2,"max_daily_entries":5,"min_free_margin":0}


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


def virtual_account(store,key,starting,account,book,bid,ask,profit,now):
    """A separate quote-marked ledger. Only complete simulated closes contribute."""
    from .position_sizing import D
    from .learning_engine import all_rows
    from .analysis_trace import stable_id
    initial=D(starting)
    if initial<=0:raise ValueError("INVALID_VIRTUAL_EQUITY")
    latest=store.page(*key,"closed",1)["rows"]
    revision=latest[0]["id"] if latest else None
    cache=getattr(book,"virtual_cache",{})
    if cache.get("revision")!=revision or not cache:
        raw=[r for r in all_rows(store,*key,"closed") if r.get("virtual_ledger")==book.virtual_ledger]
        complete={r.get("journey_id") for r in raw if r.get("data_quality")=="COMPLETE" and r.get("net_pnl") is not None}
        rows=[r for r in raw if r.get("data_quality")=="COMPLETE" or r.get("journey_id") not in complete]
        if any(r.get("data_quality")!="COMPLETE" or r.get("net_pnl") is None for r in rows):
            raise ValueError("SHADOW_RECOVERY_PENDING")
        rows.sort(key=lambda r:r["closed_at"])
        cache["rows"]=rows;cache["revision"]=revision
        book.virtual_cache=cache
    rows=cache["rows"]
    if any(t.get("position_state") in ("SUSPENDED_NO_FEED","UNRESOLVED_PATH") for t in book.open.values()):
        raise ValueError("SHADOW_RECOVERY_PENDING")
    day=now//86400000
    day_start=day*86400000
    balance=peak=start=initial
    crossing=False
    for r in rows:
        balance+=D(r["net_pnl"]);peak=max(peak,balance)
        if r["closed_at"]//86400000<day:start=balance
        elif r.get("opened",day_start)<day_start:crossing=True
    marked=balance
    reserved=D(0)
    for trade in book.open.values():
        price=bid if trade["direction"]=="BUY" else ask
        value=profit(trade,price)
        if value is None:raise ValueError("VIRTUAL_MARK_UNAVAILABLE")
        marked+=D(value)
        reserved+=D(trade["risk"]["estimated_margin"])
        if trade["opened"]<day_start:crossing=True
    baseline_id=stable_id("shadow-day-equity",book.virtual_ledger,day_start)
    baseline=store.get(*key,"shadow-day-equity",baseline_id)
    if not baseline and crossing:
        raise ValueError("SHADOW_DAY_EQUITY_UNVERIFIED")
    if not baseline:
        store.append(*key,"shadow-day-equity",baseline_id,{"equity":str(start),"basis":"UTC_DAY_EXPLICIT",
                     "virtual_ledger":book.virtual_ledger})
    else:start=D(baseline["equity"])
    old=cache.get("peak")
    if old is None:
        saved=[r for r in all_rows(store,*key,"virtual-peak") if r.get("virtual_ledger")==book.virtual_ledger]
        old=max((D(r["peak"]) for r in saved),default=initial)
    peak=max(peak,marked,old)
    if peak>old:
        # Append immutable checkpoints; the latest high is recovered after restart.
        uid="virtual-peak:"+book.virtual_ledger+":"+stable_id(str(peak))
        store.append(*key,"virtual-peak",uid,{"virtual_ledger":book.virtual_ledger,"peak":str(peak)})
    cache["peak"]=peak
    if marked<=0:marked=D(0)
    return (SimpleNamespace(equity=float(marked),margin_free=float(max(D(0),marked-reserved)),currency=getattr(account,"currency",None)),
            {"day_start_equity":float(start),"peak":float(peak),"virtual":True,
             "initial_equity":float(initial),"realized_pnl":float(balance-initial),
             "floating_pnl":float(marked-balance),"reserved_margin":str(reserved),"day_basis":"UTC_DAY_EXPLICIT"})
