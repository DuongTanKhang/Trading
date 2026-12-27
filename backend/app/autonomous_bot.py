"""Worker-owned research runtime. No MT5 imports or broker submission methods."""
import time, uuid
from dataclasses import asdict
from . import quad_market as market
from .advanced import analyze_with_insight
from .bot_store import BotStore, validate_config
from .entry_engine import scan, select
from .mtf_market import MarketCache, ENTRY_TFS
from .price_reaction import ReactionEngine, Observation
from .strategy_zones import ReactionScope, millis
from .reaction_store import ReactionStore
from .trade_plan import build_plan
from .position_sizing import broker_size, profile_binding, risk_gate
from .shadow_execution import ShadowBook
from .bot_observations import ObservationWriter
from . import strategy_versions, learning_engine
from . import demo_state as state
from .auto_mtf import SetupRegistry, CONTEXT, SETUP, ENTRY, POLICY_ID
from .analysis_trace import stable_id

class BotRuntime:
    def __init__(self, real=False, store=None):
        self.real=real
        self.store=store or BotStore(state.ROOT/("bots-real.sqlite" if real else "bots.sqlite"))
        self.writer=ObservationWriter(self.store)
        self.reaction_store=ReactionStore(state.ROOT/("bots-reactions-real.sqlite" if real else "bots-reactions.sqlite"))
        self.registry=SetupRegistry(self.reaction_store)
        self.cache=MarketCache()
        self.identity=None
        self.engine=self.book=None
        self.nonce=uuid.uuid4().hex
        self.armed=self.running=False
        self.last_command=self.last_refresh=self.last_publish=0
        self.cfg=self.frames=self.analysis=None
        self.analysis_revisions={}
        self.context={}
        self.last_output=None
        self.last_decision=None
        self.decisions=set()
        self.config_read=0
        self.config_key=None
        self.plan_cache={}
        self.plans={}
        self.attempted=set()
        self.gap=False
        self.binding=None
        self.learning_at=0

    def pause(self, slot=None):
        if self.running and slot:state.command(slot,False)
        self.running=False

    def interrupt(self, slot=None):
        self.pause(slot)
        self.armed=False
        if self.book:self.book.interrupt()
        self.registry.reset(int(time.time()*1000),"BOT_FEED_INTERRUPTED")
        self.engine=self.book=None
        self.identity=None
        self.cache=MarketCache()
        self.analysis_revisions={}
        self.plan_cache={}
        self.plans={}
        self.attempted=set()
        self.decisions=set()
        self.last_decision=None
        self.nonce=uuid.uuid4().hex
        self.last_command=0

    def close(self,slot):
        self.interrupt(slot)
        if self.writer:self.writer.close()

    def step(self, *, slot, account_key, symbol, stream, epoch, display_generation,
             read, info, tick, account, ledger, base, live, mt=None, execute=None):
        now=int(time.time()*1000)
        key=(account_key,slot,symbol)
        if key!=self.config_key or now-self.config_read>=1000:
            cfg=self.store.config(*key)
            self.config_read=now;self.config_key=key
        else:cfg=self.cfg
        if cfg is None:return
        research_risk=base.get("research_risk")
        risk_base=research_risk if "research_profile" in base else base
        self.binding=profile_binding(risk_base,symbol,account_key,info) if info and risk_base else None
        if research_risk and self.binding and cfg.get("profile_binding")==self.binding:
            cfg={**cfg,"cost_model":research_risk["cost_model"]}
        if self.real and not cfg["revision"]:
            self.publish(slot,key,stream,epoch,display_generation,cfg,
                         {"state":"IDLE","reason":"RESEARCH_OPT_IN_REQUIRED"},now)
            return
        identity=(*key,stream,epoch,cfg["revision"])
        if identity!=self.identity:
            self.interrupt(slot)
            self.identity=identity
            self.cfg=cfg
            self.book=ShadowBook(self.store,*key,writer=self.writer)
            self.book.recover()
            self.last_refresh=0
            self.frames={}
            self.analysis=None
            self.context={}
        self.cfg=cfg
        try:
            validate_config({k:v for k,v in cfg.items() if k!="revision"},real=self.real)
            version_params=strategy_versions.params_for(self.store,*key,cfg["version"])
        except ValueError as exc:
            self.pause(slot)
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"BLOCKED","reason":str(exc)},now)
            return
        if not live or tick is None or info is None:
            self.pause(slot);self.armed=False
            self.registry.suspend(now,"FEED_UNVERIFIED")
            self.analysis_revisions={}
            if self.book:self.book.interrupt()
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"STALE","reason":"FEED_UNVERIFIED"},now)
            return
        if self.running and not (state.read_strict(slot,"control",{}) or {}).get("enabled"):
            self.running=False
            self.armed=False
        if cfg["mode"] in ("SHADOW","DEMO_AUTO") and (not self.binding or cfg.get("profile_binding")!=self.binding):
            self.pause(slot);self.armed=False
            if self.book:self.book.interrupt()
        command=self.store.command(*key)
        command_id=(command["nonce"],command["seq"]) if command else None
        if command and command["nonce"]==self.nonce and command_id!=self.last_command:
            self.last_command=command_id
            action=command["action"]
            if action in ("PAUSE","KILL"):
                self.pause(slot);self.armed=False
            elif (not self.real and cfg["mode"]=="DEMO_AUTO" and cfg["policy"]=="DYNAMIC_RISK_V1"
                  and strategy_versions.demo_eligible(self.store,*key,cfg)):
                if action=="ARM":self.armed=True
                if action=="START" and self.armed:
                    self.running=True
                    state.command(slot,True)
        if cfg["mode"]!="DEMO_AUTO" or self.real:
            self.pause(slot);self.armed=False
        if cfg["mode"]=="PAUSED":
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"PAUSED","reason":"USER_PAUSED"},now)
            return
        auto=cfg["policy"]=="DYNAMIC_RISK_V1" and strategy_versions.is_v2(self.store,*key,cfg["version"])
        context_tfs=CONTEXT if auto else tuple(cfg["context_timeframes"])
        setup_tfs=SETUP if auto else (cfg["setup_timeframe"],)
        if now-self.last_refresh>=2000 or not self.frames:
            tfs=(*context_tfs,*setup_tfs,*ENTRY_TFS)
            self.frames=self.cache.refresh((account_key,symbol,stream,epoch),tfs,now,read,info)
            self.last_refresh=now
        frames=self.frames
        valid=any(frames.get(t,{}).get("state")=="READY" for t in setup_tfs) and all(
            frames.get(t,{}).get("state")=="READY" for t in context_tfs)
        if not valid:
            self.pause(slot)
            self.registry.suspend(now,"FRAME_UNAVAILABLE")
            self.analysis_revisions={}
            if self.book:self.book.interrupt()
            self.publish(slot,key,stream,epoch,display_generation,cfg,
                {"state":"WAIT","reason":"FRAME_UNAVAILABLE","frames":{t:f.get("state") for t,f in frames.items()}},now)
            return
        bid,ask=market.finite(getattr(tick,"bid",None)),market.finite(getattr(tick,"ask",None))
        basis={0:"bid",1:"last"}.get(getattr(info,"chart_mode",None))
        source=int(getattr(tick,"time_msc",0) or 0)
        price=bid if basis=="bid" else market.finite(getattr(tick,"last",None)) if basis=="last" else None
        if (not price or not bid or not ask or not 0<bid<=ask):
            self.pause(slot);self.registry.suspend(now,"QUOTE_OR_CLOCK_INVALID")
            self.book.interrupt()
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"STALE","reason":"QUOTE_OR_CLOCK_INVALID"},now)
            return
        params=self.strategy_params(slot,base)
        matrix,votes,setup_matrix,active=self.registry.update(slot=slot,account=account_key,symbol=symbol,
            stream=stream,epoch=epoch,revision=cfg["revision"],params=params,point=float(info.point),frames=frames,
            context_tfs=context_tfs,setup_tfs=setup_tfs,now=now,source=source,price=price,basis=basis)
        self.engine=next(iter(self.registry.engines.values()),None)
        if not self.engine:
            self.pause(slot)
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"WAIT","reason":"SETUP_FRAME_UNAVAILABLE"},now)
            return
        def pnl(t,exit_price):
            if mt is None:return None
            typ=mt.ORDER_TYPE_BUY if t["direction"]=="BUY" else mt.ORDER_TYPE_SELL
            value=mt.order_calc_profit(typ,symbol,float(t["volume"]),t["entry"],exit_price)
            if value is None:return None
            costs=cfg.get("cost_model") or {}
            return value-float(t["volume"])*sum(float(costs.get(k,0)) for k in ("commission_per_lot","fee_per_lot","swap_reserve_per_lot"))
        self.book.observe(bid,ask,now,pnl)
        if (not self.real and cfg["mode"]=="SHADOW" and self.binding and cfg.get("profile_binding")==self.binding
            and now-self.learning_at>=60000):
            from .learning_scheduler import schedule
            schedule(self.store,key,cfg["version"])
            self.learning_at=now
        if self.real and cfg.get("virtual_equity") is not None:
            from .real_research import virtual_account
            self.book.virtual_ledger=stable_id("virtual-ledger-v2",key,cfg["revision"],cfg["virtual_equity"])
            try:
                account,ledger=virtual_account(self.store,key,cfg["virtual_equity"],account,self.book,bid,ask,pnl,now)
            except ValueError as exc:
                self.book.interrupt()
                self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"BLOCKED","reason":str(exc)},now)
                return
        cohort=stable_id("cohort",slot,symbol,cfg["context_timeframes"],cfg["setup_timeframe"],
                         cfg["risk_mode"],cfg["risk_value"],cfg["cost_model"],cfg["target_r"],
                         cfg.get("profile_binding"),getattr(account,"currency",None),self.engine.planner.params)
        output={"state":"WAIT","reason":"WAIT_SETUP_REACTION","frames":{t:f.get("state") for t,f in frames.items()},
                "context_matrix":matrix,"setup_matrix":setup_matrix,"mtf_policy":POLICY_ID if auto else "LEGACY_FIXED",
                "context_votes":votes,"scanner":[{"timeframe":t,"state":"WAITING","reason":"WAIT_SETUP_REACTION"} for t in ENTRY_TFS],
                "plan":None,"risk":None,"zone":None,"version":cfg["version"]}
        visible=[r for _,_,r in active]
        if visible:
            nearest=min(visible,key=lambda r:abs((r.zone.low+r.zone.high)/2-price))
            output["zone"]=nearest.zone.public()
            output["reason"]="WAIT_ENTRY_STRUCTURE" if nearest.status in ("TRIGGERED","CONFIRMED") else "WAIT_ZONE_REACTION"
            output["scanner"]=[{"timeframe":t,"state":"WAITING","reason":output["reason"]} for t in ENTRY_TFS]
        choices=[]
        challengers={}
        if (not self.real and not cfg.get("demo_direct") and self.binding and cfg.get("profile_binding")==self.binding and
            cfg["policy"]=="DYNAMIC_RISK_V1" and cfg["mode"] in ("SHADOW","DEMO_AUTO")):
            for p in strategy_versions.proposals(self.store,*key)[:8]:
                if p["baseline"]==cfg["version"]:
                    challengers[p["candidate"]]=strategy_versions.params_for(self.store,*key,p["candidate"])
        trials={}
        for setup_tf,engine,rt in active:
            z=rt.zone
            if z.context.get("hidden") or rt.status not in ("TRIGGERED","CONFIRMED"):continue
            d=1 if z.direction=="BUY" else -1
            if d not in votes or -d in votes:continue
            event=next((e for e in reversed(engine.events) if e["zone_id"]==z.id and e["phase"]=="TRIGGERED"),None)
            if not event:continue
            reaction={"status":rt.status,"triggered_at_msc":rt.triggered_at_msc,"id":event["id"],
                      "closed_signal_id":rt.closed_signal_id}
            scfg={**cfg,"context_timeframes":list(context_tfs),"setup_timeframe":setup_tf,"_lookback":version_params["lookback"],
                  "_auto_v2":auto,"_tick_size":float(info.trade_tick_size)}
            rows=scan(slot=slot,symbol=symbol,zone=z,reaction=reaction,frames=frames,config=scfg,now=now,bid=bid,ask=ask)
            candidate=select(rows)
            if output["zone"] and output["zone"]["id"]==z.id:
                output["scanner"]=[{**r,"candidate":r["candidate"].public() if r["candidate"] else None} for r in rows]
            if candidate:choices.append((candidate,z,reaction,rows,scfg,rt))
            for version,parameters in challengers.items():
                trial_cfg={**scfg,"version":version,"_lookback":parameters["lookback"]}
                trial_rows=scan(slot=slot,symbol=symbol,zone=z,reaction=reaction,frames=frames,
                                config=trial_cfg,now=now,bid=bid,ask=ask)
                trial=select(trial_rows)
                if trial:
                    old_trial=trials.get(version)
                    if not old_trial or (trial.entry_bar_msc,trial.id)>(old_trial[0].entry_bar_msc,old_trial[0].id):
                        trials[version]=(trial,z,reaction,trial_cfg,rt)
        if trials and (research_risk if "research_profile" in base else market.risk_config(base,symbol)):
            for version,(trial,z,reaction,trial_cfg,rt) in trials.items():
                tid=stable_id("shadow",account_key,slot,symbol,trial.setup_id,version)
                if self.store.get(*key,"journey",tid):continue
                try:
                    p=build_plan(trial,scope=account_key,slot=slot,now=now,info=info,bid=bid,ask=ask,
                                 target_r=cfg["target_r"] if not auto else None,setup_active=True,
                                 zone=z if auto else None,frames=frames if auto else None)
                    profile=research_risk if "research_profile" in base else market.risk_config(base,symbol)
                    rs={**profile,"risk_mode":cfg["risk_mode"],"risk_value":cfg["risk_value"],"cost_model":cfg["cost_model"],
                        "profile_binding":cfg["profile_binding"]}
                    gate=risk_gate(rs,tick,info,account,ledger,now/1000,real=self.real)
                    if gate:continue
                    size=broker_size(mt,p,rs,info,account,ledger)
                    if size.reason=="READY":
                        self.store.append(*key,"candidate",trial.id,trial.public())
                        learning_engine.capture(self.store,*key,trial,z,reaction,frames,trial_cfg,now,bid,ask)
                        self.store.append(*key,"plan",p.id,{**p.public(),"risk":{k:str(v) for k,v in asdict(size).items()}})
                        slip=float(cfg["cost_model"]["slippage_ticks"])*float(info.trade_tick_size)
                        self.book.start(p,size,now,cohort,slip,rs.get("max_daily_entries",5),
                                        "DEMO_SPREAD_ONLY" if cfg["cost_model"].get("demo_assumption") else "VERIFIED_COSTS")
                except (ValueError,ArithmeticError):pass
        if not choices:
            self.publish(slot,key,stream,epoch,display_generation,cfg,output,now)
            return
        if auto:
            from .candidate_policy import ranked_choices, VERSION as ranking_version
            chosen=None;rejected=[]
            output["selection_policy"]=ranking_version
            for item in ranked_choices(choices,votes):
                c,z0,_,_,_,_=item
                if self.running and c.setup_id in self.attempted:
                    rejected.append({"candidate_id":c.id,"reason":"DUPLICATE_SETUP"});continue
                try:
                    preview=self.plans.get(c.id) or build_plan(c,scope=account_key,slot=slot,now=now,
                        info=info,bid=bid,ask=ask,setup_active=True,zone=z0,frames=frames)
                    if preview.expected_entry!=(ask if c.direction=="BUY" else bid):
                        rejected.append({"candidate_id":c.id,"reason":"QUOTE_CHANGED"});continue
                    if cfg["mode"] in ("SHADOW","DEMO_AUTO") and self.binding and cfg.get("profile_binding")==self.binding:
                        profile=research_risk or market.risk_config(base,symbol)
                        if not profile:
                            rejected.append({"candidate_id":c.id,"reason":"UNVERIFIED_PROFILE"});continue
                        rs={**profile,"risk_mode":cfg["risk_mode"],"risk_value":cfg["risk_value"],
                            "cost_model":cfg["cost_model"],"profile_binding":cfg["profile_binding"]}
                        gate=risk_gate(rs,tick,info,account,ledger,now/1000,real=self.real)
                        if gate:
                            rejected.append({"candidate_id":c.id,"reason":gate});continue
                        sized=broker_size(mt,preview,rs,info,account,ledger)
                        if sized.reason!="READY":
                            rejected.append({"candidate_id":c.id,"reason":sized.reason});continue
                    if len(self.plans)>100:self.plans.clear()
                    self.plans[c.id]=preview
                    chosen=item;break
                except (ValueError,RuntimeError,ArithmeticError) as exc:
                    rejected.append({"candidate_id":c.id,"reason":str(exc)})
            output["rejected_candidates"]=rejected
            if not chosen and rejected:output.update(state="SKIP",reason=rejected[0]["reason"])
        else:
            chosen=max(choices,key=lambda x:(x[0].entry_bar_msc,ENTRY_TFS.index(x[0].entry_timeframe),x[0].id))
        if not chosen:
            self.publish(slot,key,stream,epoch,display_generation,cfg,output,now);return
        candidate,z,reaction,rows,scfg,rt=chosen
        if auto:
            scfg={**scfg,"_context_evidence":matrix,"_setup_evidence":setup_matrix,
                  "_selection_policy":ranking_version,"_rejected_candidates":rejected}
        output.update(state="ENTRY_CANDIDATE",reason="CANDIDATE",zone=z.public(),
            scanner=[{**r,"candidate":r["candidate"].public() if r["candidate"] else None,
                      "state":"SELECTED" if r["candidate"] and r["candidate"].id==candidate.id else r["state"]} for r in rows])
        if candidate.id not in self.decisions:
            self.store.append(*key,"candidate",candidate.id,{**candidate.public(),
                "context_timeframes":list(context_tfs),"context_alignment":votes,
                "selection_policy":output.get("selection_policy","LEGACY_FIXED"),
                "rejected_candidates":output.get("rejected_candidates",[])})
            learning_engine.capture(self.store,*key,candidate,z,reaction,frames,scfg,now,bid,ask)
            self.decisions.add(candidate.id)
        try:
            plan=self.plans.get(candidate.id)
            if not plan:
                plan=build_plan(candidate,scope=account_key,slot=slot,now=now,info=info,bid=bid,ask=ask,
                                target_r=cfg["target_r"] if not auto else None,setup_active=rt.status in ("TRIGGERED","CONFIRMED"),
                                zone=z if auto else None,frames=frames if auto else None)
                if len(self.plans)>100:self.plans.clear()
                self.plans[candidate.id]=plan
            quote_matches=plan.expected_entry==(ask if plan.direction=="BUY" else bid)
            output["plan"]=plan.public()
            profile=(research_risk if "research_profile" in base else
                     (base.get("risk_profiles") or {}).get(symbol) if self.real else market.risk_config(base,symbol))
            if self.real and profile:profile={**base,**profile,"symbol":symbol}
            size=None
            if not profile:output["risk"]={"reason":"UNVERIFIED_PROFILE"}
            elif cfg["policy"]!="DYNAMIC_RISK_V1":output["risk"]={"reason":"LEGACY_FIXED"}
            elif not self.binding or cfg.get("profile_binding")!=self.binding:
                output["risk"]={"reason":"PROFILE_BINDING_REQUIRED"}
            else:
                riskcfg={**profile,"risk_mode":cfg["risk_mode"],"risk_value":cfg["risk_value"],"cost_model":cfg["cost_model"],
                         "profile_binding":cfg["profile_binding"]}
                gate=risk_gate(riskcfg,tick,info,account,ledger,now/1000,real=self.real)
                if gate:output["risk"]={"reason":gate}
                else:
                    cachekey=(plan.id,str(getattr(account,"equity",None)),str(getattr(account,"margin_free",None)),
                              str(ledger.get("day_start_equity")),str(ledger.get("peak")),self.binding)
                    if cachekey not in self.plan_cache:
                        self.plan_cache={cachekey:broker_size(mt,plan,riskcfg,info,account,ledger)}
                    size=self.plan_cache[cachekey]
                    output["risk"]={k:str(v) if v is not None else None for k,v in asdict(size).items()}
                    if not quote_matches:
                        output["risk"]={"reason":"QUOTE_CHANGED"}
                        size=None
            self.store.append(*key,"plan",plan.id,{**plan.public(),"risk":output["risk"]})
            if (cfg["mode"]=="SHADOW" or (cfg["mode"]=="DEMO_AUTO" and not cfg.get("demo_direct"))) and size and size.reason=="READY":
                slip=float(cfg["cost_model"]["slippage_ticks"])*float(info.trade_tick_size)
                self.book.start(plan,size,now,cohort,slip,riskcfg.get("max_daily_entries",5),
                                "DEMO_SPREAD_ONLY" if cfg["cost_model"].get("demo_assumption") else "VERIFIED_COSTS")
            if self.running and not self.real:
                approved=strategy_versions.demo_eligible(self.store,*key,cfg)
                if not (approved and quote_matches and size and size.reason=="READY" and rt.status=="CONFIRMED" and
                        reaction.get("closed_signal_id") and execute):
                    output["reason"]="DEMO_GATE_BLOCKED"
                else:
                    def valid():
                        current=self.store.config(*key)
                        command=self.store.command(*key)
                        return (current["revision"]==cfg["revision"] and current["mode"]=="DEMO_AUTO" and
                                command and command["nonce"]==self.nonce and command["action"]=="START" and
                                self.running and self.armed and strategy_versions.demo_eligible(self.store,*key,cfg))
                    if plan.setup_id not in self.attempted:
                        result=execute(plan,size,riskcfg,valid)
                        if result not in (None,"POSITION_OPEN"):
                            self.attempted.add(plan.setup_id)
                        output["state"]=result or "WAIT"
        except (ValueError,RuntimeError,ArithmeticError) as exc:
            self.pause(slot)
            output.update(state="BLOCKED",reason=str(exc))
        self.publish(slot,key,stream,epoch,display_generation,cfg,output,now)

    @staticmethod
    def strategy_params(slot,base):
        from .strategies import validate_params
        return validate_params(slot,base.get("params",{}))

    def publish(self,slot,key,stream,epoch,generation,cfg,data,now):
        snap={**data,"slot":slot,"symbol":key[2],"account_key":key[0],"stream_id":stream,"stream_epoch":epoch,
              "generation":generation,"config_revision":cfg["revision"],"mode":cfg["mode"],"policy":cfg["policy"],
              "setup_timeframe":cfg["setup_timeframe"],"context_timeframes":cfg["context_timeframes"],
              "instrument_binding":self.binding,
              "armed":self.armed,"running":self.running,"session_nonce":self.nonce if not self.real else None,
              "updated_at_msc":now,"real_read_only":self.real}
        scanner=[{"timeframe":r.get("timeframe"),"state":r.get("state"),"reason":r.get("reason"),
                  "candidate_id":(r.get("candidate") or {}).get("id"),"conditions":r.get("conditions",[])}
                 for r in data.get("scanner",[])]
        from .analysis_trace import stable_id
        decision=(key,stream,epoch,cfg["revision"],data.get("state"),data.get("reason"),
                  (data.get("risk") or {}).get("reason"),(data.get("plan") or {}).get("id"),
                  (data.get("zone") or {}).get("id"),stable_id("scanner",scanner),self.armed,self.running)
        if decision!=self.last_decision and (not self.real or cfg["revision"]):
            uid=stable_id("bot-decision",decision,now)
            self.store.append(*key,"decision",uid,{"time":now,"state":data.get("state"),
                "reason":data.get("reason"),"risk_reason":(data.get("risk") or {}).get("reason"),
                "plan_id":(data.get("plan") or {}).get("id"),"zone_id":(data.get("zone") or {}).get("id"),
                "scanner":scanner,"mode":cfg["mode"],"revision":cfg["revision"],
                "armed":self.armed,"running":self.running})
            self.last_decision=decision
        # Limit IPC writes to one per second, except transitions.
        signature=(decision,self.nonce)
        if signature!=self.last_output or now-self.last_publish>=1000:
            market.write(slot,"bot",snap)
            self.last_output=signature;self.last_publish=now
