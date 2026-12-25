"""Closed-bar bracket backtester: one position, signal transition, next bar fill.

OHLC is insufficient to infer order of intrabar SL/TP. If both touched, uses
SL first. Bid/ask derived from an explicitly declared candle price basis.
No leveraged FX margin simulation or cross-currency conversion.
"""
from __future__ import annotations
from datetime import datetime
from statistics import mean,stdev
from typing import Literal
from math import sqrt
from pydantic import Field
from .data import Candle
from .backtest import BacktestConfig
from .strategies import signals,validate_params

class BracketConfig(BacktestConfig):
    strategy:str="wyckoff"
    point:float=Field(default=.00001,gt=0,le=1e6)
    stop_points:int=Field(default=200,ge=1,le=100000)
    take_points:int=Field(default=400,ge=1,le=100000)
    max_loss_pct:float=Field(default=.25,gt=0,le=10)
    max_drawdown_pct:float=Field(default=3,gt=0,le=50)
    max_daily_loss_pct:float=Field(default=2,gt=0,le=50)
    max_daily_entries:int=Field(default=5,ge=1,le=1000)
    max_spread_points:float=Field(default=25,gt=0,le=100000)
    price_basis:Literal["mid","bid"]="mid"

def day(t):return datetime.fromisoformat(t.replace("Z","+00:00")).date()

def run_bracket(candles:list[Candle],cfg:BracketConfig,source:str,symbol:str,quote:str,override_states=None,bounds=None):
    params=validate_params(cfg.strategy,cfg.params)
    if cfg.segment not in ("train","holdout","full"):raise ValueError("Invalid segment")
    split=int(len(candles)*cfg.split_pct/100)
    start,end={"train":(2,split),"holdout":(max(2,split),len(candles)),"full":(2,len(candles))}[cfg.segment]
    if bounds is not None:
        start,end=bounds
        if not 2<=start<end<=len(candles):raise ValueError("Invalid fold bounds")
        split=start
    warmup=max(2,params.get("slow",params.get("period",2)))
    if end-max(start,warmup)<10:raise ValueError("Insufficient bars")
    desired=signals(candles,cfg.strategy,params) if override_states is None else override_states
    if len(desired)!=len(candles):raise ValueError("Signal length mismatch")
    cash=peak=equity=cfg.initial_balance
    daily_start=equity;last_day=None;daily_entries=0;trade=None;trades=[];curve=[];fees=0.;skips={};max_dd=0.;daily_end={}
    stopped=False
    def skip(reason):skips[reason]=skips.get(reason,0)+1
    def spread(bar):
        return bar.spread_bps if bar.spread_bps is not None else cfg.spread_bps
    def quoteprice(bar,raw,side):
        # side=+1 -> ask; side=-1 -> bid. Spread proportional to observed bar price.
        s=spread(bar)/10000
        return raw*(1+side*s/2) if cfg.price_basis=="mid" else raw*(1+s if side==1 else 1)
    def slip(price,side):return price*(1+side*cfg.slippage_bps/10000)
    def close(bar,price,reason):
        nonlocal cash,trade,fees
        t=trade
        gross=(price-t["entry"])*cfg.units*t["direction"]
        cash+=gross-cfg.commission_per_side
        fees+=cfg.commission_per_side
        pnl=gross-t["entry_fee"]-cfg.commission_per_side-t["carry"]
        trades.append({"entry_time":t["time"],"exit_time":bar.time,"side":"LONG" if t["direction"]==1 else "SHORT","entry":round(t["entry"],8),"exit":round(price,8),"units":cfg.units,"pnl":round(pnl,4),"explicit_costs":round(t["entry_fee"]+cfg.commission_per_side+t["carry"],4),"stop":t["sl"],"take":t["tp"],"reason":reason,"signal_time":t["signal_time"]})
        trade=None
    def mark(bar,raw=None):
        if not trade:return cash
        raw=bar.close if raw is None else raw
        p=slip(quoteprice(bar,raw,-trade["direction"]),-trade["direction"])
        return cash+(p-trade["entry"])*trade["direction"]*cfg.units-cfg.commission_per_side
    def check_exit(bar):
        if not trade:return False
        t=trade;d=t["direction"]
        o=quoteprice(bar,bar.open,-d);lo=quoteprice(bar,bar.low,-d);hi=quoteprice(bar,bar.high,-d)
        if (o-t["sl"])*d<=0:
            close(bar,slip(o,-d),"STOP_GAP");return True
        if (o-t["tp"])*d>=0:
            close(bar,t["tp"],"TAKE_GAP_CONSERVATIVE");return True
        stop=(lo<=t["sl"] if d==1 else hi>=t["sl"])
        take=(hi>=t["tp"] if d==1 else lo<=t["tp"])
        if stop:
            close(bar,slip(t["sl"],-d),"STOP_BOTH_TOUCHED" if take else "STOP");return True
        if take:
            close(bar,t["tp"],"TAKE");return True
        return False
    for i in range(start,end):
        bar=candles[i];current_day=day(bar.time)
        if last_day is None or current_day!=last_day:
            if last_day is not None and trade:
                charge=(current_day-last_day).days*cfg.overnight_charge
                cash-=charge;fees+=charge;trade["carry"]+=charge
            daily_start=mark(bar,bar.open);daily_entries=0;last_day=current_day
        exited=check_exit(bar)
        open_equity=mark(bar,bar.open)
        if open_equity<=0 or 100*(peak-open_equity)/max(peak,1)>=cfg.max_drawdown_pct:stopped=True
        d=desired[i-1]
        fresh=i>=warmup and d!=0 and d!=desired[i-2]
        if fresh and not trade and not exited:
            price=slip(quoteprice(bar,bar.open,d),d)
            risk=cfg.stop_points*cfg.point*cfg.units+2*cfg.commission_per_side
            spread_points=(quoteprice(bar,bar.open,1)-quoteprice(bar,bar.open,-1))/cfg.point
            if stopped:skip("DRAWDOWN")
            elif daily_start<=0 or (daily_start-open_equity)*100/max(daily_start,1)>=cfg.max_daily_loss_pct:skip("DAILY_LOSS")
            elif daily_entries>=cfg.max_daily_entries:skip("DAILY_ENTRIES")
            elif spread_points>cfg.max_spread_points+1e-7:skip("SPREAD")
            elif risk>open_equity*cfg.max_loss_pct/100:skip("STOP_RISK")
            elif price*cfg.units+cfg.commission_per_side>cash:skip("NOTIONAL")
            elif min(price-d*cfg.stop_points*cfg.point,price+d*cfg.take_points*cfg.point)<=0:skip("PRICE_BOUNDS")
            else:
                trade={"entry":price,"sl":price-d*cfg.stop_points*cfg.point,"tp":price+d*cfg.take_points*cfg.point,"time":bar.time,"signal_time":candles[i-1].time,"direction":d,"entry_fee":cfg.commission_per_side,"carry":0.}
                cash-=cfg.commission_per_side;fees+=cfg.commission_per_side;daily_entries+=1
                check_exit(bar)
        if i==end-1 and trade:close(bar,slip(quoteprice(bar,bar.close,-trade["direction"]),-trade["direction"]),"END_OF_TEST")
        equity=mark(bar);peak=max(equity,peak);dd=100*(peak-equity)/max(peak,1)
        max_dd=max(dd,max_dd);stopped=stopped or dd>=cfg.max_drawdown_pct
        curve.append({"time":bar.time,"equity":round(equity,4),"drawdown":round(dd,4)})
        daily_end[current_day]=equity
    wins=[t["pnl"] for t in trades if t["pnl"]>0];losses=[t["pnl"] for t in trades if t["pnl"]<0]
    ds=list(daily_end.values())
    daily_returns=[b/a-1 for a,b in zip(ds,ds[1:]) if a>0]
    sharpe=mean(daily_returns)/stdev(daily_returns)*sqrt(252) if len(daily_returns)>=20 and stdev(daily_returns)>0 else None
    metrics={"initial_balance":cfg.initial_balance,"final_balance":round(cash,4),"net_pnl":round(cash-cfg.initial_balance,4),"return_pct":round((cash/cfg.initial_balance-1)*100,4),"max_drawdown_pct":round(max_dd,4),"trades":len(trades),"win_rate":round(len(wins)/len(trades)*100,2) if trades else 0,"profit_factor":round(sum(wins)/-sum(losses),4) if losses else None,"explicit_costs":round(fees,4),"skipped_notional":skips.get("NOTIONAL",0),"skipped_reasons":skips,"sharpe_daily_annualized":round(sharpe,4) if sharpe is not None else None}
    return {"metrics":metrics,"equity":curve,"trades":trades,"config":{**cfg.model_dump(),"params":params,"execution_model":"bracket_v1"},"dataset":{"source":source,"symbol":symbol,"quote_currency":quote},"period":{"start":candles[start].time,"end":candles[end-1].time,"bars":end-start,"split_time":candles[split].time},"assumptions":["Closed-bar signal transition; entry next candle open, bracket stop/take anchored at fill.","Both SL and TP in one bar: SL first; adverse gap at open, favorable gap capped at target.","No leverage; fixed base units; quote currency only. Spread derived from declared bid/mid basis; costs approximated.","Drawdown is sampled at candle close; intrabar drawdown can be higher. Max drawdown/daily loss prevent new entries; cannot guarantee stop price. Closing remaining position at end is a research liquidation, not a broker command.","Daily Sharpe annualized sqrt(252), zero risk-free, requires 20 returns; not a forecast."]}
