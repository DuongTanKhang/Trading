"""Research-only event simulation. No broker, no live prices, no orders."""
from __future__ import annotations
from datetime import datetime
from .data import Candle
from .strategies import signals, validate_params
from pydantic import BaseModel, Field, ConfigDict

class BacktestConfig(BaseModel):
    model_config=ConfigDict(extra="forbid", allow_inf_nan=False)
    dataset_id: str
    strategy: str = "sma_cross"
    params: dict[str,int|float] = Field(default_factory=dict)
    initial_balance: float = Field(default=10_000,ge=100,le=100_000_000)
    units: float = Field(default=1000,gt=0,le=1_000_000)
    spread_bps: float = Field(default=1.2,ge=0,le=1000)
    slippage_bps: float = Field(default=0.2,ge=0,le=1000)
    commission_per_side: float = Field(default=0.15,ge=0,le=10000)
    overnight_charge: float = Field(default=0,ge=0,le=10000)
    split_pct: int = Field(default=70,ge=50,le=90)
    segment: str = "holdout"

def _dt(t): return datetime.fromisoformat(t.replace("Z","+00:00"))

def run_backtest(candles: list[Candle], cfg: BacktestConfig, source: str, symbol: str, quote: str) -> dict:
    params=validate_params(cfg.strategy,cfg.params)
    if cfg.segment not in ("train","holdout","full"):raise ValueError("Phân đoạn không hợp lệ.")
    split=int(len(candles)*cfg.split_pct/100)
    start,end={"train":(1,split),"holdout":(split,len(candles)),"full":(1,len(candles))}[cfg.segment]
    warmup = params.get("slow",params.get("period",2))
    if end-max(start,warmup)<10:raise ValueError("Không đủ nến cho phân đoạn hoặc warmup.")
    desired=signals(candles,cfg.strategy,params)
    cash=cfg.initial_balance
    peak=cash
    equity_curve=[]
    trades=[]
    pos=0
    entry=0.0
    entry_time=""
    costs=0.0
    carry=0.0
    entry_fee=0.0
    skipped=0
    def fill(bar, direction, at_close=False):
        mid=bar.close if at_close else bar.open
        spread=bar.spread_bps if bar.spread_bps is not None else cfg.spread_bps
        # Full spread = bid-to-ask; half plus slippage on each side.
        return mid*(1+direction*(spread/2+cfg.slippage_bps)/10000)
    def close_position(bar, at_close=False):
        nonlocal pos,cash,costs,carry
        price=fill(bar,-pos,at_close)
        pnl=(price-entry)*cfg.units*pos-entry_fee-cfg.commission_per_side-carry
        cash+=(price-entry)*cfg.units*pos-cfg.commission_per_side
        costs+=cfg.commission_per_side
        trades.append({"entry_time":entry_time,"exit_time":bar.time,"side":"LONG" if pos==1 else "SHORT",
            "entry":round(entry,8),"exit":round(price,8),"units":cfg.units,"pnl":round(pnl,4),"explicit_costs":round(entry_fee+cfg.commission_per_side+carry,4)})
        pos=0;carry=0
    max_dd=0
    for i in range(start,end):
        bar=candles[i]
        prior=candles[i-1]
        if pos:
            days=max(0,(_dt(bar.time).date()-_dt(prior.time).date()).days)
            charge=days*cfg.overnight_charge
            cash-=charge;carry+=charge;costs+=charge
        target=desired[i-1] if i>=warmup else 0
        if target!=pos:
            if pos:close_position(bar)
            if target:
                price=fill(bar,target)
                # Conservative fully funded notional simulation; no margin/leverage.
                if price*cfg.units+cfg.commission_per_side>cash:
                    skipped+=1
                else:
                    pos=target;entry=price;entry_time=bar.time;entry_fee=cfg.commission_per_side
                    cash-=entry_fee;costs+=entry_fee
        if i==end-1 and pos:close_position(bar,True)
        mark=(fill(bar,-pos,True)-entry)*cfg.units*pos-cfg.commission_per_side if pos else 0
        equity=cash+mark
        peak=max(peak,equity)
        dd=100*(peak-equity)/peak if peak>0 else 0
        max_dd=max(max_dd,dd)
        equity_curve.append({"time":bar.time,"equity":round(equity,4),"drawdown":round(dd,4)})
    wins=[t["pnl"] for t in trades if t["pnl"]>0]
    losses=[t["pnl"] for t in trades if t["pnl"]<0]
    result={"initial_balance":cfg.initial_balance,"final_balance":round(cash,4),"net_pnl":round(cash-cfg.initial_balance,4),
        "return_pct":round(100*(cash/cfg.initial_balance-1),4),"max_drawdown_pct":round(max_dd,4),
        "trades":len(trades),"win_rate":round(100*len(wins)/len(trades),2) if trades else 0,
        "profit_factor":round(sum(wins)/-sum(losses),4) if losses else None,
        "explicit_costs":round(costs,4),"skipped_notional":skipped}
    return {"metrics":result,"equity":equity_curve,"trades":trades,"config":{**cfg.model_dump(),"params":params},
        "dataset":{"source":source,"symbol":symbol,"quote_currency":quote},"period":{"start":candles[start].time,"end":candles[end-1].time,"bars":end-start,"split_time":candles[split].time},
        "assumptions":["Tín hiệu từ nến đóng, mô phỏng fill ở open nến sau.","Đóng vị thế còn lại ở close kỳ kiểm thử.","Giá spread/slippage đã phản ánh trực tiếp vào fill; phí commission riêng.","Overnight tính đơn giản theo ngày UTC; không mô phỏng lịch triple swap, margin hay requote.","Kết quả chỉ tính theo đơn vị đồng tiền định giá; không quy đổi FX hay đòn bẩy."]}
