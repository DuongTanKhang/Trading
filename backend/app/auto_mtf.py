"""Versioned research timeframes. Chart selection never changes this policy."""
from .advanced import analyze_with_insight
from .analysis_trace import stable_id
from .quad_market import TIMEFRAMES
from .price_reaction import ReactionEngine, Observation
from .strategy_zones import ReactionScope

POLICY_ID="auto-mtf-2.0"
CONTEXT=("H4","H1")
SETUP=("H1","M30","M15")
ENTRY=("M1","M3","M5")


class SetupRegistry:
    def __init__(self,store):
        self.store=store;self.engines={};self.openings={};self.known_closes={};self.context={};self.analysis={}

    def suspend(self,now,reason):
        for engine in self.engines.values():engine.suspend(now,reason)

    def reset(self,now,reason):
        self.suspend(now,reason);self.engines.clear();self.openings.clear();self.known_closes.clear();self.context.clear();self.analysis.clear()

    def update(self, *, slot, account, symbol, stream, epoch, revision, params, point,
               frames, context_tfs, setup_tfs, now, source, price, basis, style="",namespace=""):
        matrix={};votes=[];active=[]
        def analysis_for(tf,frame):
            key=(account,symbol,stream,epoch,revision,tf,frame["opening"],frame["bars"][-1].opened_at_msc)
            if key not in self.analysis:
                self.analysis[key]=analyze_with_insight([b.candle for b in frame["bars"]],slot,params)
                if len(self.analysis)>32:self.analysis.pop(next(iter(self.analysis)))
            return self.analysis[key]
        for tf in context_tfs:
            f=frames.get(tf,{})
            if f.get("state")!="READY":
                matrix[tf]={"state":"UNAVAILABLE","direction":0};continue
            key=(account,symbol,stream,epoch,revision,tf,f["opening"],f["bars"][-1].opened_at_msc)
            if key not in self.context:
                analysis=analysis_for(tf,f)
                decisions=getattr(analysis,"decisions",[])
                direction=(decisions[-1].get("bias",analysis.states[-1] if analysis.states else 0)
                           if decisions else analysis.states[-1] if analysis.states else 0)
                events=[str(e.kind) for e in analysis.events[-3:]]
                methods=([{k:v[k] for k in ("strategy","target")} for v in decisions[-1].get("votes",[])]
                         if slot=="hybrid" and decisions else [])
                self.context[key]={"state":"READY","direction":direction,"known_at_msc":now,
                    "bar_time_msc":f["bars"][-1].opened_at_msc,"method_votes":methods,
                    "evidence":events,"id":stable_id("context",key,direction,events)}
            row=self.context[key];matrix[tf]=row;votes.append(row["direction"])
        if len(self.context)>32:self.context=dict(list(self.context.items())[-16:])
        setups={}
        for tf in setup_tfs:
            f=frames.get(tf,{})
            if f.get("state")!="READY":
                if tf in self.engines:self.engines[tf].suspend(now,"FRAME_UNAVAILABLE")
                self.openings.pop(tf,None);self.known_closes.pop(tf,None);setups[tf]={"state":"UNAVAILABLE"};continue
            opening=f["opening"]
            scope=ReactionScope(slot,account,symbol,tf,stream,epoch,revision,"bot-reaction-2",style,namespace)
            if tf not in self.engines:self.engines[tf]=ReactionEngine(scope,params,point,self.store)
            engine=self.engines[tf];old=self.openings.get(tf)
            known_close=f["bars"][-1].opened_at_msc
            if old!=opening or self.known_closes.get(tf)!=known_close:
                candles=[b.candle for b in f["bars"]]
                if old and old!=opening and opening-old==TIMEFRAMES[tf]*1000:
                    engine.reconcile_closed_bar({"time":old,"close":candles[-1].close,"volume":candles[-1].volume},now,
                                                analysis_for(tf,f))
                elif old and old!=opening:engine.suspend(now,"SETUP_BAR_GAP")
                engine.refresh_zones(candles,analysis_for(tf,f),now)
                self.openings[tf]=opening
                self.known_closes[tf]=known_close
            if not opening<=source<opening+TIMEFRAMES[tf]*1000:
                engine.suspend(now,"QUOTE_OR_CLOCK_INVALID");setups[tf]={"state":"CLOCK_MISMATCH"};continue
            engine.observe(Observation(scope,opening,source,now,source,price,basis,True,True,f.get("forming",{})))
            rows=[r for r in engine.zones.values() if not r.zone.context.get("hidden")]
            nearest=sorted(rows,key=lambda r:(abs((r.zone.low+r.zone.high)/2-price),r.zone.id))[:5]
            setups[tf]={"state":"WATCHING" if rows else "SCANNING","count":len(rows),"known_at_msc":now,
                "bar_time_msc":f["bars"][-1].opened_at_msc,
                "zones":[{"id":r.zone.id,"kind":r.zone.kind,"direction":r.zone.direction,
                          "status":r.status,"known_at_msc":r.zone.available_from_msc,
                          "evidence":list(r.zone.source_event_ids)} for r in nearest]}
            active.extend((tf,engine,r) for r in rows)
        return matrix,votes,setups,active
