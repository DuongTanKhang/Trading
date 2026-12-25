"""Educational deterministic strategy examples. Signals use only completed bars."""
from collections import deque
from .data import Candle
from .advanced import ADVANCED, IDS, analyze

STRATEGIES = [
    {"id":"sma_cross","name":"SMA Crossover","family":"Trend following","description":"Mô phỏng giao cắt hai đường trung bình.","defaults":{"fast":12,"slow":36}},
    {"id":"breakout","name":"Donchian Breakout","family":"Breakout","description":"Mô phỏng phá vỡ biên giá của các nến trước.","defaults":{"period":24}},
    {"id":"mean_reversion","name":"Z-score Reversion","family":"Mean reversion","description":"Mô phỏng độ lệch so với trung bình trượt.","defaults":{"period":30,"entry_z":2.0,"exit_z":0.5}},
] + ADVANCED

def validate_params(strategy: str, params: dict) -> dict:
    defaults = next((p["defaults"] for p in STRATEGIES if p["id"] == strategy),None)
    if defaults is None:
        raise ValueError("Chiến lược không tồn tại.")
    if set(params)-set(defaults):
        raise ValueError("Tham số không được hỗ trợ.")
    p={**defaults,**params}
    def whole(k,lo,hi):
        n=p[k]
        if isinstance(n,bool) or not isinstance(n,(int,float)) or int(n)!=n or not lo<=n<=hi:
            raise ValueError(f"{k}: cần số nguyên từ {lo} đến {hi}.")
        p[k]=int(n)
    if strategy in IDS:
        whole("period",12,300); whole("confirm",2,20); whole("hold",2,100)
    elif strategy=="sma_cross":
        whole("fast",2,100); whole("slow",3,300)
        if p["fast"]>=p["slow"]: raise ValueError("fast phải nhỏ hơn slow.")
    else:
        whole("period",3,300)
        if strategy=="mean_reversion":
            for k in ("entry_z","exit_z"):
                if isinstance(p[k],bool) or not isinstance(p[k],(int,float)) or not 0<=p[k]<=5: raise ValueError(f"{k} không hợp lệ.")
                p[k]=float(p[k])
            if not 0<=p["exit_z"]<p["entry_z"]: raise ValueError("exit_z phải nhỏ hơn entry_z.")
    return p

def signals(candles: list[Candle], strategy: str, params: dict) -> list[int]:
    """Return target position -1/0/1 for next bar. No future bar access."""
    p=validate_params(strategy,params)
    if strategy in IDS:return analyze(candles,strategy,p)[0]
    out=[]
    target=0
    for i,bar in enumerate(candles):
        if strategy=="sma_cross" and i+1>=p["slow"]:
            closes=[c.close for c in candles[i-p["slow"]+1:i+1]]
            fast=sum(closes[-p["fast"]:])/p["fast"]
            slow=sum(closes)/p["slow"]
            target=1 if fast>slow else -1 if fast<slow else 0
        elif strategy=="breakout" and i>=p["period"]:
            window=candles[i-p["period"]:i]
            if bar.close>max(c.high for c in window): target=1
            elif bar.close<min(c.low for c in window): target=-1
        elif strategy=="mean_reversion" and i+1>=p["period"]:
            window=[c.close for c in candles[i-p["period"]+1:i+1]]
            m=sum(window)/len(window)
            sd=(sum((x-m)**2 for x in window)/len(window))**0.5
            z=(bar.close-m)/sd if sd else 0
            if target and (abs(z)<=p["exit_z"] or (target==1 and z>=0) or (target==-1 and z<=0)): target=0
            elif not target:
                if z<=-p["entry_z"]:target=1
                elif z>=p["entry_z"]:target=-1
        out.append(target)
    return out
