"""Conservative, account/specification-scoped cost evidence. Unknown costs stay unknown."""
from .analysis_trace import stable_id
from .position_sizing import D
from .research_evidence import EvidenceStore

VERSION="observed-cost-v2.0"


def estimate_cost(*, scope, fingerprint, currency, spec, deals, fills, since_msc, now_msc, schedule=None):
    """Deals must be from this account and captured during the current spec observation period."""
    def result(status,reason,**extra):
        return {"status":status,"reason":reason,"currency":currency,"source":VERSION,
                "observed_at_msc":now_msc,**extra}
    try:
        if not currency:return result("UNKNOWN","ACCOUNT_CURRENCY_UNAVAILABLE")
        groups={}
        for d in deals or ():
            if (d.get("symbol")!=scope[2] or d.get("type") not in (0,1) or d.get("entry") not in (0,1,3)
                or not d.get("position_id") or int(d.get("time_msc") or 0)<since_msc):continue
            groups.setdefault(d["position_id"],[]).append(d)
        samples=[]
        for pid,rows in groups.items():
            ins=[d for d in rows if d["entry"]==0];outs=[d for d in rows if d["entry"] in (1,3)]
            vin=sum((D(d["volume"]) for d in ins),D(0));vout=sum((D(d["volume"]) for d in outs),D(0))
            if not ins or not outs or vin<=0 or vin!=vout:continue
            # A position must be observed from opening through closure, including partial fills.
            if min(d["time_msc"] for d in ins)>=max(d["time_msc"] for d in outs):continue
            commission=sum((max(D(0),-D(d["commission"])) for d in rows),D(0))/vin
            fee=sum((max(D(0),-D(d["fee"])) for d in rows),D(0))/vin
            swap=sum((max(D(0),-D(d["swap"])) for d in rows),D(0))/vin
            duration=max(d["time_msc"] for d in outs)-min(d["time_msc"] for d in ins)
            samples.append((str(pid),commission,fee,swap,duration))
        valid_fills=[]; tick=D(spec["trade_tick_size"])
        if tick<=0:raise ValueError()
        for f in fills or ():
            if int(f.get("time_msc") or 0)<since_msc:continue
            requested,actual=D(f["requested_price"]),D(f["fill_price"])
            if min(requested,actual)>0:valid_fills.append(abs(actual-requested)/tick)
        # A separately reviewed official schedule may establish zero fees or a swap reserve.
        official=bool(schedule and schedule.get("fingerprint")==fingerprint and schedule.get("currency")==currency
            and schedule.get("source_ref") and schedule.get("approved") is True
            and int(schedule.get("valid_until_msc",0))>now_msc)
        if len(samples)<3 and not official:
            return result("INSUFFICIENT_HISTORY","COMPLETE_ROUND_TRIPS_REQUIRED",sample_count=len(samples))
        if len(valid_fills)<3 and not official:
            return result("ESTIMATED_RESEARCH_ONLY","SLIPPAGE_EVIDENCE_REQUIRED",sample_count=len(samples))
        if official:
            costs={k:str(D(schedule[k])) for k in ("commission_per_lot","fee_per_lot","swap_reserve_per_lot","slippage_ticks")}
            source="REVIEWED_BROKER_SCHEDULE";evidence=[schedule["source_ref"]]
        else:
            commission=max(x[1] for x in samples);fee=max(x[2] for x in samples)
            if commission==0 or fee==0:
                return result("ESTIMATED_RESEARCH_ONLY","ZERO_COST_REQUIRES_BROKER_SCHEDULE",sample_count=len(samples))
            overnight=[x[3] for x in samples if x[4]>=86400000]
            if D(spec["swap_mode"])!=0 and (len(overnight)<3 or max(overnight)==0):
                return result("ESTIMATED_RESEARCH_ONLY","SWAP_RESERVE_UNVERIFIED",sample_count=len(samples))
            swap=D(0) if D(spec["swap_mode"])==0 else max(overnight)*2
            costs={"commission_per_lot":str(commission*D("1.25")),"fee_per_lot":str(fee*D("1.25")),
                   "swap_reserve_per_lot":str(swap),"slippage_ticks":str(max(valid_fills)*2+1)}
            source="OBSERVED_ROUND_TRIPS_WITH_RESERVE_V2";evidence=[x[0] for x in samples]
        if any(D(v)<0 for v in costs.values()):raise ValueError()
        overnight=None
        if official:
            try:
                item=schedule["overnight_evidence"]
                if (item.get("source_ref") and int(item["horizon_days"])>=14
                    and item.get("triple_swap_day") in (0,1,2,3,4,5,6,"DISABLED")
                    and D(item["gap_reserve_per_lot"])>=0):
                    overnight={**item,"valid_until_msc":int(schedule["valid_until_msc"])}
            except (KeyError,TypeError,ValueError,ArithmeticError):pass
        uid=stable_id(VERSION,fingerprint,currency,costs,source,*([overnight] if overnight else []))
        return result("VERIFIED","COST_EVIDENCE_AVAILABLE",id=uid,sample_count=len(samples),
                      evidence_ids=evidence,model={**costs,"verified":True},model_source=source,
                      **({"overnight_evidence":overnight} if overnight else {}))
    except (KeyError,ValueError,TypeError,ArithmeticError):return result("UNKNOWN","INVALID_COST_EVIDENCE")


class CostMonitor:
    def __init__(self,store=None):
        self.store=store or EvidenceStore();self.cache={}

    def update(self,scope,fingerprint,currency,spec,deals,fills,now_msc):
        ident=stable_id("cost-scope-v2",scope,fingerprint)
        cached=self.cache.get(ident)
        if cached and now_msc-cached[0]<30000:return cached[1]
        observed=self.store.latest("spec_observed",ident)
        if not observed:
            observed={"since_msc":now_msc,"fingerprint":fingerprint,"currency":currency}
            self.store.put("spec_observed",ident,fingerprint,observed,now_msc)
        schedule=self.store.latest("broker_schedule",ident)
        result=estimate_cost(scope=scope,fingerprint=fingerprint,currency=currency,spec=spec,deals=deals,
            fills=fills,since_msc=observed["since_msc"],now_msc=now_msc,schedule=schedule)
        self.store.put("cost",ident,result.get("id",result["reason"]),result,now_msc)
        self.cache[ident]=(now_msc,result)
        return result
