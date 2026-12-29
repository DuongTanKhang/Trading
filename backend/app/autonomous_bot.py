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
from .position_sizing import broker_size, profile_binding, risk_gate, RiskPurpose, account_risk_snapshot
from .shadow_execution import ShadowBook
from .bot_observations import ObservationWriter
from . import strategy_versions, learning_engine
from . import demo_state as state
from .auto_mtf import SetupRegistry, CONTEXT, SETUP, ENTRY, POLICY_ID
from .analysis_trace import stable_id
from .shadow_metrics import measure_cycle,summary as cycle_summary

class BotRuntime:
    def __init__(self, real=False, store=None, research_style=None, writer=None):
        self.real=real
        self.research_style=research_style
        self.last_snapshot=None
        self.comparisons={}
        self.comparison_summary={}
        self.calendar=None
        self.native_context=None
        self.position_calendar=None
        self.native_key=None
        self.native_arm_evidence=None
        self.calendar_key=None
        self.calendar_at=0
        self.virtual_start=None
        self.management_status={"status":"MANAGEMENT_PAUSED","positions":[]}
        self.management_events=[];self.management_events_at=0
        self.owns_writer=writer is None
        self.store=store or BotStore(state.ROOT/("bots-real.sqlite" if real else "bots.sqlite"))
        self.writer=writer or ObservationWriter(self.store)
        self.reaction_store=ReactionStore(state.ROOT/("bots-reactions-real.sqlite" if real else "bots-reactions.sqlite"))
        self.registry=SetupRegistry(self.reaction_store)
        self.cache=MarketCache()
        self.identity=None
        self.engine=self.book=None
        self.retired_books={}
        self.nonce=uuid.uuid4().hex
        self.armed=self.running=False
        self.control_phase="DISARMED"
        self.stop_reason=None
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
        self.daily_cache=None
        self.execution_facts={}
        self.funnel=None
        self.method_cache={}

    def pause(self, slot=None, reason=None):
        if self.running and slot:state.command(slot,False)
        self.running=False
        self.armed=False
        self.native_arm_evidence=None
        self.control_phase="DISARMED"
        if reason:self.stop_reason=reason

    def interrupt(self, slot=None):
        self.pause(slot)
        self.armed=False
        if self.book:self.book.interrupt()
        for book in self.retired_books.values():book.interrupt()
        self.retired_books.clear()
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
        self.management_status={"status":"MANAGEMENT_PAUSED","positions":[]}
        self.management_events=[];self.management_events_at=0
        for child in self.comparisons.values():child.interrupt()
        self.comparisons.clear()
        self.comparison_summary={}

    def close(self,slot):
        self.interrupt(slot)
        if self.writer and self.owns_writer:self.writer.close()

    @measure_cycle
    def step(self, *, slot, account_key, symbol, stream, epoch, display_generation,
             read, info, tick, account, ledger, base, live, mt=None, execute=None):
        now=int(time.time()*1000)
        self.execution_facts={}
        key=(account_key,slot,symbol)
        if key!=self.config_key or now-self.config_read>=1000:
            cfg=self.store.config(*key)
            self.config_read=now;self.config_key=key
        else:cfg=self.cfg
        if cfg is None:return
        if self.research_style:
            from .trading_styles import style_config
            cfg={**cfg,**style_config(self.research_style),"mode":"SHADOW","compare_styles":False,
                 "research_entry_variant":None,"scalp_variant":None,"scalp_confirmation":None,
                 "scalp_policy_version":None,"demo_direct":False}
        research_risk=base.get("research_risk")
        risk_base=research_risk if "research_profile" in base else base
        self.binding=profile_binding(risk_base,symbol,account_key,info) if info and risk_base else None
        self.spread_policy_id=((risk_base or {}).get("spread_policy") or {}).get("id") or ""
        if research_risk and self.binding and cfg.get("profile_binding")==self.binding:
            cfg={**cfg,"cost_model":research_risk["cost_model"]}
        if self.real and not cfg["revision"]:
            self.publish(slot,key,stream,epoch,display_generation,cfg,
                         {"state":"IDLE","reason":"RESEARCH_OPT_IN_REQUIRED"},now)
            return
        identity=(*key,stream,epoch,cfg["revision"],self.binding,stable_id("cost",cfg.get("cost_model")))
        if identity!=self.identity:
            previous_book=self.book if self.identity and self.identity[:5]==identity[:5] else None
            previous_retired=self.retired_books.copy() if previous_book else {}
            previous_comparisons=self.comparisons if previous_book else {}
            if previous_book:
                self.book=None;self.retired_books={};self.comparisons={}
            if self.identity is not None:
                self.nonce=uuid.uuid4().hex
                self.last_command=0
                self.stop_reason="BOT_SESSION_CHANGED"
            self.interrupt(slot)
            self.virtual_start=None
            self.identity=identity
            from .entry_funnel import EntryFunnel
            self.funnel=EntryFunnel(self.store,key)
            self.method_cache={}
            self.cfg=cfg
            namespace=("compare:"+self.research_style if self.research_style else
                       "active:"+(cfg.get("active_style") or "LEGACY"))
            self.book=ShadowBook(self.store,*key,writer=self.writer,namespace=namespace)
            if cfg["mode"]=="SHADOW" or self.research_style or (cfg["mode"]=="DEMO_AUTO" and not cfg.get("demo_direct")):
                # A mode change increments the config revision. Bind the simulation to
                # its policy, not the mode or revision, so its risk history survives.
                binding_id=stable_id("simulation-binding-v1",key,self.research_style,*
                    (cfg.get(k) for k in ("version","active_style","style_version","scalp_variant",
                    "scalp_confirmation","scalp_policy_version","research_entry_variant","profile_binding","risk_mode",
                    "risk_value","cost_model","virtual_equity","daily_target_mode","daily_target_value")))
                saved=self.store.get(*key,"simulation-binding",binding_id)
                old_kind="compare-start" if self.research_style else "shadow-start"
                old_namespace=namespace+":"+str(cfg["revision"]) if cfg.get("active_style") or self.research_style else ""
                old=self.store.get(*key,old_kind,stable_id(old_kind,key,old_namespace))
                initial=(saved or old or {}).get("equity") or cfg.get("virtual_equity") or (
                    getattr(account,"equity",None) if not self.real else None)
                try:self.virtual_start=float(initial) if initial is not None and float(initial)>0 else None
                except (ValueError,TypeError,OverflowError):self.virtual_start=None
                if (self.virtual_start and self.binding and cfg.get("profile_binding")==self.binding
                    and cfg.get("cost_model")):
                    legacy_ledger=(stable_id("virtual-ledger-v2",key,cfg["revision"],cfg["virtual_equity"])
                                   if not cfg.get("active_style") and not self.research_style and cfg.get("virtual_equity")
                                   else None)
                    legacy=(saved or {}).get("ledger") or (legacy_ledger if old else None)
                    from .shadow_ledger import resolve_ledger
                    cohort_row,compatible=resolve_ledger(self.store,key,style=cfg.get("active_style"),
                        variant=cfg.get("research_entry_variant") or cfg.get("scalp_variant"),
                        lane="COMPARE" if self.research_style else "PRIMARY",initial=self.virtual_start,
                        costs=cfg.get("cost_model"),profile=self.binding,legacy=legacy)
                    self.virtual_start=float(cohort_row["initial_equity"])
                    self.book.virtual_ledger=cohort_row["ledger"]
                    self.book.cost_model=cfg.get("cost_model")
                    self.book.ledger_compatible=compatible
                else:self.virtual_start=None
            if previous_book and getattr(previous_book,"virtual_ledger",None)==getattr(self.book,"virtual_ledger",None):
                previous_book.ledger_compatible=getattr(self.book,"ledger_compatible",True)
                self.book=previous_book
            else:
                retained=previous_retired.pop(getattr(self.book,"virtual_ledger",None),None)
                if retained:
                    retained.ledger_compatible=getattr(self.book,"ledger_compatible",True)
                    self.book=retained
                else:self.book.recover()
                if previous_book and getattr(previous_book,"virtual_ledger",None) and previous_book.open:
                    previous_retired[previous_book.virtual_ledger]=previous_book
            self.retired_books=previous_retired
            if previous_comparisons:self.comparisons=previous_comparisons
            from .shadow_ledger import open_ledgers
            active_ledger=getattr(self.book,"virtual_ledger",None)
            self.retired_books.pop(active_ledger,None)
            for lid in open_ledgers(self.store,key,self.research_style)-set(self.retired_books)-{active_ledger}:
                retired=ShadowBook(self.store,*key,writer=self.writer)
                retired.virtual_ledger=lid
                retired.recover()
                self.retired_books[lid]=retired
            self.book.config_revision=cfg["revision"]
            self.book.profile_binding=self.binding
            self.book.time_offset_ms=base.get("_time_offset_ms")
            self.last_refresh=0
            self.frames={}
            self.analysis=None
            self.context={}
        self.cfg=cfg
        from .demo_ledger import account_key as identity_key
        try:
            demo_verified=bool(not self.real and mt and account.trade_mode==mt.ACCOUNT_TRADE_MODE_DEMO
                               and identity_key(account.server,account.login)==account_key)
        except (AttributeError,ValueError,TypeError):demo_verified=False
        self.execution_facts={**base.get("_execution_state",{}),"demo_verified":demo_verified,
            "feed_verified":bool(live),"version_eligible":strategy_versions.demo_eligible(self.store,*key,cfg)
                if cfg.get("mode")=="DEMO_AUTO" else False,
            "profile_bound":bool(self.binding and cfg.get("profile_binding")==self.binding)}
        from .position_sizing import account_risk_snapshot
        self.execution_facts["account_risk"]=account_risk_snapshot(risk_base,account,ledger)
        try:
            limits=risk_base or {}
            age=now-int(tick.time_msc)
            from .spread_policy import evaluate_spread
            spread_result=evaluate_spread(limits,tick,info,now,bool(limits.get("spread_policy")))
            spread=(float(tick.ask)-float(tick.bid))/float(info.point)
            import math
            if not math.isfinite(spread):raise ValueError("INVALID_QUOTE")
            cost=cfg.get("cost_model") or {}
            self.execution_facts.update(quote_fresh=0<=age<=float(limits["max_tick_age_sec"])*1000,
                quote_details={"age_ms":age},spread_ok=spread_result.passed,
                spread_details={**spread_result.details,"decision_code":spread_result.code},
                cost_available=cost.get("verified") is True or cost.get("demo_assumption") is True,
                cost_source="DEMO_ASSUMED" if cost.get("demo_assumption") else
                            "VERIFIED" if cost.get("verified") else "UNVERIFIED")
        except (AttributeError,KeyError,ValueError,TypeError,ArithmeticError):pass
        try:
            validate_config({k:v for k,v in cfg.items() if k!="revision"},real=self.real)
            version_params=strategy_versions.params_for(self.store,*key,cfg["version"])
        except ValueError as exc:
            self.pause(slot)
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"BLOCKED","reason":str(exc)},now)
            return
        if not live or tick is None or info is None:
            self.pause(slot,"FEED_UNVERIFIED");self.armed=False
            self.registry.suspend(now,"FEED_UNVERIFIED")
            self.analysis_revisions={}
            if self.book:self.book.interrupt()
            for book in self.retired_books.values():book.interrupt()
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"STALE","reason":"FEED_UNVERIFIED"},now)
            return
        # Position monitoring needs a verified quote, not a complete analysis frame.
        def pnl(t,exit_price):
            if mt is None:return None
            costs=t.get("locked_costs")
            if not costs:return None
            typ=mt.ORDER_TYPE_BUY if t["direction"]=="BUY" else mt.ORDER_TYPE_SELL
            value=mt.order_calc_profit(typ,symbol,float(t["volume"]),t["entry"],exit_price)
            if value is None:return None
            return value-float(t["volume"])*sum(float(costs.get(k,0)) for k in
                ("commission_per_lot","fee_per_lot","swap_reserve_per_lot"))
        quote_bid,quote_ask=market.finite(getattr(tick,"bid",None)),market.finite(getattr(tick,"ask",None))
        if self.book and quote_bid and quote_ask and 0<quote_bid<=quote_ask:
            self.book.observe(quote_bid,quote_ask,now,pnl,frames=self.frames,calendar=self.position_calendar,
                              profile=self.binding,verify_profile=True)
            self.book.inspect_history(base.get("_shadow_history"),now,base.get("_time_offset_ms"),self.binding)
            for lid,book in list(self.retired_books.items()):
                book.observe(quote_bid,quote_ask,now,pnl,frames=self.frames,calendar=self.position_calendar,
                             profile=self.binding,verify_profile=True)
                book.inspect_history(base.get("_shadow_history"),now,base.get("_time_offset_ms"),self.binding)
                if not book.open:self.retired_books.pop(lid,None)
        if self.running and not (state.read_strict(slot,"control",{}) or {}).get("enabled"):
            self.running=False
            self.armed=False
        if cfg["mode"]=="DEMO_AUTO" and (not self.binding or cfg.get("profile_binding")!=self.binding):
            self.pause(slot,"PROFILE_BINDING_REQUIRED");self.armed=False
            if self.book:self.book.interrupt()
        command=self.store.command(*key)
        command_id=(command["nonce"],command["seq"]) if command else None
        if (command and command["nonce"]==self.nonce and command["revision"]==cfg["revision"]
            and command_id!=self.last_command):
            self.last_command=command_id
            action=command["action"]
            if action in ("PAUSE","KILL"):
                self.pause(slot);self.armed=False
                self.control_phase="PAUSED" if action=="PAUSE" else "KILLED"
                self.stop_reason="USER_"+action
            elif (not self.real and cfg["mode"]=="DEMO_AUTO" and cfg["policy"]=="DYNAMIC_RISK_V1"
                  and strategy_versions.demo_eligible(self.store,*key,cfg)):
                if action=="ARM":
                    self.armed=True;self.control_phase="ARMED";self.stop_reason=None
                if action=="START" and self.armed:
                    self.running=True
                    self.control_phase="RUNNING_REQUESTED"
                    state.command(slot,True)
        if cfg["mode"]!="DEMO_AUTO" or self.real:
            self.pause(slot);self.armed=False
        if cfg["mode"]=="PAUSED":
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"PAUSED","reason":"USER_PAUSED"},now)
            return
        if cfg["mode"]=="SHADOW":
            from .shadow_readiness import shadow_pending
            if "research_profile" in base:
                pending=shadow_pending(cfg,base.get("research_profile"),self.binding,check_runtime=True)
            else:
                pending=(["RISK_BUDGET_REQUIRED"] if cfg.get("risk_value") is None else [])
                if not self.binding or cfg.get("profile_binding")!=self.binding:
                    pending.append("PROFILE_BINDING_REQUIRED")
            if pending:
                self.pause(slot,pending[0])
                self.publish(slot,key,stream,epoch,display_generation,cfg,
                    {"state":"WAIT","reason":pending[0],"shadow_pending":pending},now)
                return
        style=cfg.get("active_style")
        auto=cfg["policy"]=="DYNAMIC_RISK_V1" and (bool(style) or strategy_versions.is_v2(self.store,*key,cfg["version"]))
        if style:
            from .trading_styles import get_style_policy,policy_frames
            sp=get_style_policy(style)
            context_tfs,setup_tfs,entry_tfs=sp.context_tfs,sp.setup_tfs,sp.entry_tfs
            if cfg.get("scalp_variant"):
                from .scalp_policy import scalp_policy
                sp=scalp_policy(cfg["scalp_variant"])
                context_tfs,setup_tfs,entry_tfs=sp.required_context_tfs,sp.setup_tfs,sp.entry_tfs
            elif cfg.get("research_entry_variant") and style=="SCALPING":
                context_tfs=("M15",)
        else:
            context_tfs=CONTEXT if auto else tuple(cfg["context_timeframes"])
            setup_tfs=SETUP if auto else (cfg["setup_timeframe"],)
            entry_tfs=ENTRY_TFS
        from .session_calendar import calendar_status,calendar_gate
        profile=base.get("research_profile") or {}
        server=(profile.get("metadata") or {}).get("server") or base.get("server") or base.get("_calendar_server")
        calendar_binding={"slot":slot,"server":server,"fingerprint":profile.get("fingerprint"),
            "stream_id":stream,"stream_epoch":epoch,"generation":display_generation,
            "time_proof":base.get("_calendar_time_proof") or {}} if server and profile.get("fingerprint") else None
        calendar_key=(key,(calendar_binding or {}).get("fingerprint"),
                      (base.get("_calendar_time_proof") or {}).get("status"),stream,epoch,display_generation,
                      (base.get("_calendar_time_proof") or {}).get("binding"),
                      (base.get("_calendar_time_proof") or {}).get("time_offset_ms"))
        if self.calendar_key!=calendar_key or now-self.calendar_at>=5000:
            self.calendar,self.calendar_status=calendar_status(account_key,symbol,now,binding=calendar_binding)
            self.calendar_key=calendar_key;self.calendar_at=now
        calendar=self.calendar
        calendar_ok,calendar_reason,_=calendar_gate(calendar,now)
        from .mt5_native_session import NATIVE, native_context, native_entry_gate, native_dated_status
        native_selected=cfg.get("session_policy")==NATIVE and not self.real
        self.native_context=None;self.native_key=None
        if calendar_binding and (native_selected or cfg["mode"] in ("OBSERVE","SHADOW")):
            template=market.read(slot,"calendar-template",{}) or {}
            self.native_context,native_reason=native_context(template,calendar_binding,account_key,symbol,now,
                dated=calendar,dated_status=native_dated_status(self.calendar_status,calendar_binding,account_key,symbol))
            self.native_key=calendar_key
        plan_calendar=calendar
        if native_selected:
            plan_calendar=self.native_context
        elif not (calendar and calendar.session_at(now)) and style in ("SCALPING","INTRADAY") and cfg["mode"] in ("OBSERVE","SHADOW"):
            plan_calendar=self.native_context
        self.position_calendar=plan_calendar
        self.execution_facts["simulation_calendar_ok"]=bool(plan_calendar and plan_calendar.session_at(now))
        self.execution_facts["simulation_calendar_source"]=("UNVERIFIED" if not
            self.execution_facts["simulation_calendar_ok"] else "NATIVE_WEEKLY_CURRENT_WINDOW"
            if plan_calendar is self.native_context else "VERIFIED_DATED")
        def native_check(ctx,stamp,direction=None,started=False):
            from .trading_styles import get_style_policy
            permission=None
            if direction:
                fn=base.get("_native_permission")
                permission=fn(direction) if fn else "TRADE_MODE_UNVERIFIED"
                policy=(research_risk or {}).get("spread_policy") or {}
                observations=(research_risk or {}).get("spread_observations") or {}
                if policy.get("approved") is not True or policy.get("mode")!="NORMALIZED_V1":
                    return False,"SPREAD_POLICY_REQUIRED"
                if (not ctx or (research_risk or {}).get("_native_spread_evidence")!=ctx.evidence_id
                    or observations.get("source")!="NATIVE_OBSERVED_DISTRIBUTION"
                    or observations.get("evidence_id")!=ctx.evidence_id):
                    return False,"WAIT_SPREAD_WARMUP"
            hold=get_style_policy(style).max_hold_seconds if style in ("SCALPING","INTRADAY") else 0
            return native_entry_gate(ctx,stamp,demo=demo_verified,policy=cfg.get("session_policy"),
                started=started,style=style,permission=permission,max_hold=hold)
        if native_selected:
            calendar_ok,calendar_reason=native_check(self.native_context,now,started=True)
            if not self.native_context:
                calendar_reason=native_reason if calendar_binding else "NATIVE_SESSION_UNVERIFIED"
            if self.armed:
                evidence=self.native_context.evidence_id if self.native_context else None
                if not evidence or self.native_arm_evidence and self.native_arm_evidence!=evidence:
                    self.pause(slot,"NATIVE_SESSION_CHANGED")
                    self.nonce=uuid.uuid4().hex
                else:self.native_arm_evidence=evidence
        self.execution_facts["session_policy"]=cfg.get("session_policy","STRICT_DATED")
        self.execution_facts["native_session"]=(self.native_context.public(now) if self.native_context else None)
        if research_risk:
            obs=research_risk.get("spread_observations") or {}
            evidence=research_risk.get("_native_spread_evidence")
            if (native_selected and (not self.native_context or evidence!=self.native_context.evidence_id)
                or not native_selected and cfg["mode"]=="DEMO_AUTO" and
                    (evidence or obs.get("source")=="NATIVE_OBSERVED_DISTRIBUTION")):
                research_risk={**research_risk,"spread_observations":None,"_native_spread_evidence":None}
        if native_selected:
            policy=(research_risk or {}).get("spread_policy") or {}
            evidence=(research_risk or {}).get("_native_spread_evidence")
            self.execution_facts["native_spread_ok"]=bool(policy.get("approved") is True and
                policy.get("mode")=="NORMALIZED_V1" and self.native_context and
                evidence==self.native_context.evidence_id and self.execution_facts.get("spread_ok"))
        self.execution_facts.update(calendar_ok=calendar_ok,calendar_reason=calendar_reason,
                                    calendar_detail=self.calendar_status)
        if cfg.get("compare_styles") and not self.research_style:
            read=self.compare_styles(dict(slot=slot,account_key=account_key,symbol=symbol,stream=stream,epoch=epoch,
                display_generation=display_generation,read=read,info=info,tick=tick,account=account,ledger=ledger,
                base=base,live=live,mt=mt,execute=None))
        elif self.comparisons:
            for child in self.comparisons.values():child.interrupt()
            self.comparisons.clear();self.comparison_summary={}
        if now-self.last_refresh>=2000 or not self.frames:
            tfs=policy_frames(style) if style else (*context_tfs,*setup_tfs,*ENTRY_TFS)
            if cfg.get("scalp_variant"):tfs=(*tfs,"H1")
            self.frames=self.cache.refresh((account_key,symbol,stream,epoch),tfs,now,read,info,calendar=calendar,
                time_offset_ms=base.get("_time_offset_ms"),
                allow_unverified_history_gaps=cfg["mode"] in ("OBSERVE","SHADOW"))
            self.last_refresh=now
        frames=self.frames
        valid=any(frames.get(t,{}).get("state")=="READY" for t in setup_tfs) and all(
            frames.get(t,{}).get("state")=="READY" for t in context_tfs)
        if not valid:
            self.pause(slot)
            self.registry.suspend(now,"FRAME_UNAVAILABLE")
            self.analysis_revisions={}
            self.publish(slot,key,stream,epoch,display_generation,cfg,
                {"state":"WAIT","reason":"FRAME_UNAVAILABLE","frames":{t:f.get("state") for t,f in frames.items()},
                 "frame_reasons":{t:f["reason"] for t,f in frames.items() if f.get("reason")}},now)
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
        funnel_session=plan_calendar.session_at(now) if plan_calendar else None
        funnel_session=(f"{funnel_session.trading_day}@{funnel_session.start_msc}" if funnel_session else None)
        def record(stage,reason,*,tf=None,setup=None,candidate=None,known=None,checks=(),transition=None,
                   plan=None,journey=None):
            if self.funnel:
                variant=cfg.get("research_entry_variant")
                version=("method-entry-research-1.0:"+variant if variant else cfg["version"])
                stage={"ENTRY_CANDIDATE":"CANDIDATE_CREATED","ZONE_TESTING":"ZONE_TOUCHED",
                       "ZONE_TRIGGERED":"REACTION_CONFIRMED"}.get(stage,stage)
                self.funnel.record(stage,reason,now=now,version=version,style=self.research_style or style,
                    variant=cfg.get("research_entry_variant") or cfg.get("scalp_variant"),tf=tf,setup=setup,candidate=candidate,known=known,
                    checks=checks,profile=self.binding,transition=transition,session=funnel_session,
                    ledger=getattr(self.book,"virtual_ledger",None),revision=cfg["revision"],plan=plan,journey=journey,
                    session_grade=self.execution_facts.get("simulation_calendar_source"))
        for tf,frame in frames.items():
            if frame.get("state")=="READY" and frame.get("bars"):
                record("BAR_SCANNED","CLOSED_BAR_AVAILABLE",tf=tf,known=frame["bars"][-1].opened_at_msc)
        matrix,votes,setup_matrix,active=self.registry.update(slot=slot,account=account_key,symbol=symbol,
            stream=stream,epoch=epoch,revision=cfg["revision"],params=params,point=float(info.point),frames=frames,
            context_tfs=tuple(dict.fromkeys((*context_tfs,"H1"))) if cfg.get("scalp_variant") else context_tfs,
            setup_tfs=setup_tfs,now=now,source=source,price=price,basis=basis,style=style or "",
            namespace=("compare" if self.research_style else "active") if style else "")
        self.engine=next(iter(self.registry.engines.values()),None)
        if not self.engine:
            self.pause(slot)
            self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"WAIT","reason":"SETUP_FRAME_UNAVAILABLE"},now)
            return
        if (not self.real and not self.research_style and cfg["mode"]=="SHADOW" and self.binding and cfg.get("profile_binding")==self.binding
            and now-self.learning_at>=60000):
            from .learning_scheduler import schedule
            schedule(self.store,key,cfg["version"])
            self.learning_at=now
        broker_account,broker_ledger=account,ledger
        simulation_account=simulation_ledger=None
        if self.virtual_start:
            from .real_research import virtual_account
            try:
                simulation_account,simulation_ledger=virtual_account(self.store,key,self.virtual_start,
                                                broker_account,self.book,bid,ask,pnl,now)
            except ValueError as exc:
                self.publish(slot,key,stream,epoch,display_generation,cfg,{"state":"BLOCKED","reason":str(exc)},now)
                return
        if getattr(self.book,"ledger_compatible",True) is False:
            self.publish(slot,key,stream,epoch,display_generation,cfg,
                         {"state":"BLOCKED","reason":"SHADOW_COHORT_BINDING_CHANGED"},now)
            return
        if simulation_ledger is None and (cfg["mode"]=="SHADOW" or self.research_style):
            self.publish(slot,key,stream,epoch,display_generation,cfg,
                         {"state":"WAIT","reason":"SHADOW_VIRTUAL_LEDGER_REQUIRED"},now)
            return
        simulation_primary=cfg["mode"]=="SHADOW" or bool(self.research_style)
        risk_account=simulation_account if simulation_primary else broker_account
        risk_ledger=simulation_ledger if simulation_primary else {**broker_ledger,"broker_verified":demo_verified}
        if simulation_ledger:
            self.execution_facts["simulation_risk"]=account_risk_snapshot(risk_base,simulation_account,simulation_ledger)
            self.execution_facts["simulation_equity"]={"equity":simulation_account.equity,
                "currency":simulation_account.currency,**simulation_ledger}
        else:
            self.execution_facts["simulation_risk"]=None
            self.execution_facts["simulation_equity"]=None
        purpose=(RiskPurpose.SHADOW_SIMULATION if simulation_primary
                 else RiskPurpose.BROKER_DEMO_PREFLIGHT)
        cohort=stable_id("cohort",slot,symbol,cfg["context_timeframes"],cfg["setup_timeframe"],
                         cfg["risk_mode"],cfg["risk_value"],cfg["cost_model"],cfg["target_r"],
                         cfg.get("profile_binding"),getattr(risk_account,"currency",None),self.engine.planner.params,
                         style or "LEGACY",cfg.get("management_policy_version"),self.research_style)
        if style:
            from .style_research import binding as style_binding_for
            style_binding=style_binding_for(*key,cfg)
        else:style_binding=None
        broker_day_start=None
        if style and not self.real and not self.research_style and cfg["mode"]!="SHADOW":
            from .daily_target import broker_day_equity
            broker_day_start=broker_day_equity(self.store,key,calendar,now,getattr(broker_account,"equity",None),
                                               getattr(broker_account,"currency",None))
        def daily_status(refresh=False,broker_refresh=False):
            if not style:return {}
            from .daily_target import evaluate,shadow_evidence
            stamp=int(time.time()*1000)
            cache_key=(key,cfg["revision"],style_binding)
            if (not refresh and self.daily_cache and self.daily_cache[0]==cache_key
                and stamp-self.daily_cache[1]<2000):
                return self.daily_cache[2]
            shadow_cfg={**cfg,"_shadow_ledger":getattr(self.book,"virtual_ledger",None)}
            try:shadow=shadow_evidence(self.store,key,shadow_cfg,calendar,stamp,style_binding)
            except (ValueError,RuntimeError,ArithmeticError,TypeError):shadow={"complete":False}
            shadow_equity=None
            if self.virtual_start and mt is not None:
                try:
                    from .real_research import virtual_account
                    virtual,_=virtual_account(self.store,key,self.virtual_start,broker_account,self.book,bid,ask,pnl,stamp)
                    shadow_equity=virtual.equity
                except (ValueError,ArithmeticError,TypeError):pass
            result={"SHADOW":evaluate(self.store,key,shadow_cfg,calendar,stamp,"SHADOW",shadow,shadow_equity)}
            if not self.real and not self.research_style and cfg["mode"]!="SHADOW":
                try:
                    fn=base.get("_daily_evidence")
                    evidence=fn(cfg,calendar,stamp,broker_refresh) if fn else {"complete":False}
                except Exception:
                    evidence={"complete":False}
                result["DEMO"]=evaluate(self.store,key,{**cfg,"_account_currency":getattr(broker_account,"currency",None)},calendar,stamp,"DEMO",evidence,
                                        getattr(broker_account,"equity",None))
            self.daily_cache=(cache_key,stamp,result)
            return result
        daily=daily_status() if style else {}
        output={"state":"WAIT","reason":"WAIT_SETUP_REACTION","frames":{t:f.get("state") for t,f in frames.items()},
                "research_history_gaps":{t:f["history_gaps"] for t,f in frames.items() if f.get("history_gaps")},
                "context_matrix":matrix,"setup_matrix":setup_matrix,"mtf_policy":POLICY_ID if auto else "LEGACY_FIXED",
                "context_votes":votes,"scanner":[{"timeframe":t,"state":"WAITING","reason":"WAIT_SETUP_REACTION"} for t in entry_tfs],
                "plan":None,"risk":None,"zone":None,"version":cfg["version"],
                "calendar_state":self.calendar_status}
        if style:
            output["daily_target"]=daily
            output.update(trading_style=style,style_version=sp.version,management_policy_version=cfg["management_policy_version"],
                          management_timeframes=list(sp.management_tfs))
            if cfg.get("scalp_variant"):
                output.update(scalp_variant=cfg["scalp_variant"],scalp_confirmation=cfg["scalp_confirmation"],
                              scalp_policy_version=cfg["scalp_policy_version"],reference_timeframes=["H1"],
                              setup_timeframes=list(setup_tfs))
        if cfg.get("research_entry_variant"):
            active=[]
            output.update(research_entry_variant=cfg["research_entry_variant"],
                          research_entry_version="method-entry-research-1.0",reason="WAIT_METHOD_SETUP")
        else:
            for tf,engine,rt in active:
                for event in engine.events:
                    if event.get("zone_id")==rt.zone.id:
                        record("ZONE_"+event["phase"],event.get("reason_code") or event["phase"],tf=tf,
                               setup=rt.zone.setup_id,known=event.get("detected_at_msc"),transition=event["id"])
        visible=[r for _,_,r in active]
        if visible:
            nearest=min(visible,key=lambda r:abs((r.zone.low+r.zone.high)/2-price))
            output["zone"]=nearest.zone.public()
            output["reason"]="WAIT_ENTRY_STRUCTURE" if nearest.status in ("TRIGGERED","CONFIRMED") else "WAIT_ZONE_REACTION"
            output["scanner"]=[{"timeframe":t,"state":"WAITING","reason":output["reason"]} for t in entry_tfs]
        choices=[]
        if cfg.get("research_entry_variant"):
            from .method_runtime import research_choices
            found,method_rows=research_choices(store=self.store,key=key,variant=cfg["research_entry_variant"],
                style=style,style_version=cfg["style_version"],setup_tfs=setup_tfs,entry_tfs=entry_tfs,
                frames=frames,matrix=matrix,now=now,bid=bid,ask=ask,point=float(info.point),
                cache=self.method_cache,record=record)
            choices.extend(found)
            output["scanner"]=[{**row,"candidate":row["candidate"].public() if row["candidate"] else None}
                               for row in method_rows] or output["scanner"]
            if found:
                output["zone"]=found[0][1].public()
                output["reason"]="WAIT_ENTRY_STRUCTURE"
        challengers={}
        if (not self.real and not style and not self.research_style and not cfg.get("demo_direct") and self.binding and cfg.get("profile_binding")==self.binding and
            cfg["policy"]=="DYNAMIC_RISK_V1" and cfg["mode"] in ("SHADOW","DEMO_AUTO")):
            for p in strategy_versions.proposals(self.store,*key)[:8]:
                if p["baseline"]==cfg["version"]:
                    challengers[p["candidate"]]=strategy_versions.params_for(self.store,*key,p["candidate"])
        trials={}
        for setup_tf,engine,rt in active:
            z=rt.zone
            if z.context.get("hidden") or rt.status not in ("TRIGGERED","CONFIRMED"):continue
            d=1 if z.direction=="BUY" else -1
            if cfg.get("scalp_variant"):
                from .scalp_policy import context_allows
                if not context_allows(cfg["scalp_variant"],d,matrix,z,frames,now,slot):continue
            elif d not in votes or -d in votes:
                record("CONTEXT_REJECTED","CONTEXT_MISMATCH",tf=setup_tf,setup=z.setup_id,
                       known=z.available_from_msc)
                continue
            event=next((e for e in reversed(engine.events) if e["zone_id"]==z.id and e["phase"]=="TRIGGERED"),None)
            if not event:continue
            reaction={"status":rt.status,"triggered_at_msc":rt.triggered_at_msc,"id":event["id"],
                      "closed_signal_id":rt.closed_signal_id}
            scfg={**cfg,"context_timeframes":list(context_tfs),"setup_timeframe":setup_tf,"_lookback":version_params["lookback"],
                  "_auto_v2":auto,"_tick_size":float(info.trade_tick_size),"_style":style or "",
                  "_style_version":cfg.get("style_version") or "", "_params":params,
                  "_scope":account_key,"_scalp_context_valid":True,"_feed_verified":bool(live),
                  "_scalp_context_evidence":matrix if cfg.get("scalp_variant") else None}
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
                                 zone=z if auto else None,frames=frames if auto else None,calendar=plan_calendar,
                                 risk_profile_binding=self.binding or "",spread_policy_id=self.spread_policy_id)
                    profile=research_risk if "research_profile" in base else market.risk_config(base,symbol)
                    rs={**profile,"risk_mode":cfg["risk_mode"],"risk_value":cfg["risk_value"],"cost_model":cfg["cost_model"],
                        "profile_binding":cfg["profile_binding"]}
                    gate=risk_gate(rs,tick,info,simulation_account,simulation_ledger or {},now/1000,
                                   purpose=RiskPurpose.SHADOW_SIMULATION)
                    if gate:continue
                    size=broker_size(mt,p,rs,info,simulation_account,simulation_ledger)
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
            chosen=None;rejected=[];previews={}
            output["selection_policy"]=ranking_version
            for item in ranked_choices(choices,votes):
                c,z0,_,_,_,_=item
                if self.running and c.setup_id in self.attempted:
                    rejected.append({"candidate_id":c.id,"reason":"DUPLICATE_SETUP"});continue
                try:
                    cached=self.plans.get(c.id)
                    if c.scalp_variant:
                        cached=self.scalp_preview(c,z0,key=(account_key,slot,symbol),cached=cached,now=now,
                            info=info,bid=bid,ask=ask,frames=frames,calendar=plan_calendar,cfg=cfg)
                        self.plans[c.id]=cached
                    if cached and (cached.expected_entry!=(ask if c.direction=="BUY" else bid) or now>=cached.valid_until_msc):
                        self.plans.pop(c.id,None);cached=None
                    preview=cached or build_plan(c,scope=account_key,slot=slot,now=now,
                        info=info,bid=bid,ask=ask,setup_active=True,zone=z0,frames=frames,calendar=plan_calendar,
                         cost_model_id=stable_id("cost-model",cfg.get("cost_model")),
                         risk_profile_binding=self.binding or "",spread_policy_id=self.spread_policy_id)
                    previews[c.id]=preview
                    if preview.expected_entry!=(ask if c.direction=="BUY" else bid):
                        rejected.append({"candidate_id":c.id,"reason":"QUOTE_CHANGED"});continue
                    if cfg["mode"] in ("SHADOW","DEMO_AUTO") and self.binding and cfg.get("profile_binding")==self.binding:
                        profile=research_risk or market.risk_config(base,symbol)
                        if not profile:
                            rejected.append({"candidate_id":c.id,"reason":"UNVERIFIED_PROFILE","stage":"RISK_REJECTED"});continue
                        rs={**profile,"risk_mode":cfg["risk_mode"],"risk_value":cfg["risk_value"],
                            "cost_model":cfg["cost_model"],"profile_binding":cfg["profile_binding"],
                            "broker_day_start_equity":broker_day_start if purpose==RiskPurpose.BROKER_DEMO_PREFLIGHT and
                                cfg.get("daily_target_mode")!="OFF" else None}
                        gate=risk_gate(rs,tick,info,risk_account,risk_ledger,now/1000,purpose=purpose)
                        if gate:
                            rejected.append({"candidate_id":c.id,"reason":gate,"stage":"RISK_REJECTED"});continue
                        sized=broker_size(mt,preview,rs,info,risk_account,risk_ledger)
                        if sized.reason!="READY":
                            rejected.append({"candidate_id":c.id,"reason":sized.reason,"stage":"RISK_REJECTED"});continue
                        from .position_sizing import style_cost_gate
                        cost_gate=style_cost_gate(mt,preview,rs,info,bid,ask,sized.volume)
                        if cost_gate:
                            rejected.append({"candidate_id":c.id,"reason":cost_gate,"stage":"RISK_REJECTED"});continue
                    if len(self.plans)>100:
                        if c.scalp_variant:
                            self.plans={k:v for k,v in self.plans.items() if v.valid_until_msc>now}
                        else:self.plans.clear()
                    self.plans[c.id]=preview
                    chosen=item;break
                except (ValueError,RuntimeError,ArithmeticError) as exc:
                    detail={}
                    if str(exc)=="STRUCTURAL_EXIT_TARGET_UNAVAILABLE":
                        from .exit_planner import plan_exit
                        _,levels=plan_exit(c,z0,frames,now)
                        detail={"exit_levels":levels[:12]}
                    rejected.append({"candidate_id":c.id,"reason":str(exc),"stage":"PLAN_REJECTED",**detail})
            output["rejected_candidates"]=rejected
            for rejection in rejected:
                item=next((x for x in choices if x[0].id==rejection["candidate_id"]),None)
                if item:
                    c=item[0]
                    record(rejection.get("stage","CANDIDATE_REJECTED"),rejection["reason"],tf=c.entry_timeframe,setup=c.setup_id,
                           candidate=c.id,known=c.known_at_msc,checks=rejection.get("exit_levels",()))
            if not chosen and rejected:
                first=rejected[0]
                observed=next((i for i in choices if i[0].id==first["candidate_id"]),None)
                output.update(state="SKIP",reason=first["reason"])
                if observed:
                    c,_,r,_,_,rt0=observed
                    output.update(analysis_ready=True,setup_active=rt0.status in ("TRIGGERED","CONFIRMED"),
                        entry_confirmed=(bool(c.entry_confirmation_id) if c.scalp_variant else
                                         rt0.status=="CONFIRMED" and bool(r.get("closed_signal_id"))))
                if first["candidate_id"] in previews:
                    output["plan"]=previews[first["candidate_id"]].public()
                    output["risk"]={"reason":first["reason"]}
        else:
            chosen=max(choices,key=lambda x:(x[0].entry_bar_msc,ENTRY_TFS.index(x[0].entry_timeframe),x[0].id))
        if not chosen:
            self.publish(slot,key,stream,epoch,display_generation,cfg,output,now);return
        candidate,z,reaction,rows,scfg,rt=chosen
        record("ENTRY_CANDIDATE","CANDIDATE",tf=candidate.entry_timeframe,setup=candidate.setup_id,
               candidate=candidate.id,known=candidate.known_at_msc,checks=candidate.conditions)
        if auto:
            scfg={**scfg,"_context_evidence":matrix,"_setup_evidence":setup_matrix,
                  "_selection_policy":ranking_version,"_rejected_candidates":rejected}
        output.update(state="ENTRY_CANDIDATE",reason="CANDIDATE",zone=z.public(),analysis_ready=True,
            setup_active=rt.status in ("TRIGGERED","CONFIRMED"),
            entry_confirmed=(bool(candidate.entry_confirmation_id and candidate.confirmation_policy_version)
                if candidate.scalp_variant else rt.status=="CONFIRMED" and bool(reaction.get("closed_signal_id"))),
            entry_confirmation_id=candidate.entry_confirmation_id,
            scanner=[{**r,"candidate":r["candidate"].public() if r["candidate"] else None,
                      "state":("ANALYSIS_READY" if candidate.scalp_variant else "SELECTED") if r["candidate"] and r["candidate"].id==candidate.id else r["state"]} for r in rows])
        if candidate.id not in self.decisions:
            self.store.append(*key,"candidate",candidate.id,{**candidate.public(),
                "context_timeframes":list(context_tfs),"context_alignment":votes,
                "daily_target":daily,
                "selection_policy":output.get("selection_policy","LEGACY_FIXED"),
                "rejected_candidates":output.get("rejected_candidates",[])})
            learning_engine.capture(self.store,*key,candidate,z,reaction,frames,scfg,now,bid,ask)
            self.decisions.add(candidate.id)
        plan=None
        try:
            plan=self.plans.get(candidate.id)
            if not plan:
                plan=build_plan(candidate,scope=account_key,slot=slot,now=now,info=info,bid=bid,ask=ask,
                                target_r=cfg["target_r"] if not auto else None,setup_active=rt.status in ("TRIGGERED","CONFIRMED"),
                                zone=z if auto else None,frames=frames if auto else None,calendar=plan_calendar,
                                 cost_model_id=stable_id("cost-model",cfg.get("cost_model")),
                                 risk_profile_binding=self.binding or "",spread_policy_id=self.spread_policy_id)
                if len(self.plans)>100:self.plans.clear()
                self.plans[candidate.id]=plan
            if style:
                from dataclasses import replace
                plan=replace(plan,daily_target_state=daily)
            quote_matches=plan.expected_entry==(ask if plan.direction=="BUY" else bid)
            output["plan"]=plan.public()
            output["quote"]={"bid":bid,"ask":ask,"expected_entry":plan.expected_entry,
                "candidate_age_msc":now-(candidate.entry_evidence.get("available_at_msc") or candidate.known_at_msc),
                "revision_no":plan.revision_no,"revision_reason":plan.revision_reason}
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
                         "profile_binding":cfg["profile_binding"],
                         "broker_day_equity_required":purpose==RiskPurpose.BROKER_DEMO_PREFLIGHT and cfg.get("daily_target_mode")!="OFF",
                         "broker_day_start_equity":broker_day_start if purpose==RiskPurpose.BROKER_DEMO_PREFLIGHT else None}
                gate=risk_gate(riskcfg,tick,info,risk_account,risk_ledger,now/1000,purpose=purpose)
                if gate:output["risk"]={"reason":gate}
                else:
                    cachekey=(plan.id,str(getattr(risk_account,"equity",None)),str(getattr(risk_account,"margin_free",None)),
                              str(risk_ledger.get("day_start_equity")),str(risk_ledger.get("peak")),self.binding)
                    if cachekey not in self.plan_cache:
                        self.plan_cache={cachekey:broker_size(mt,plan,riskcfg,info,risk_account,risk_ledger)}
                    size=self.plan_cache[cachekey]
                    output["risk"]={k:str(v) if v is not None else None for k,v in asdict(size).items()}
                    if size.reason=="READY":
                        from .position_sizing import style_cost_gate
                        cost_reason=style_cost_gate(mt,plan,riskcfg,info,bid,ask,size.volume,now)
                        if cost_reason:
                            output["risk"]={"reason":cost_reason}
                            size=None
                    if not quote_matches:
                        output["risk"]={"reason":"QUOTE_CHANGED"}
                        size=None
            self.store.append(*key,"plan",plan.id,{**plan.public(),"risk":output["risk"]})
            risk_reason=(output.get("risk") or {}).get("reason")
            record("PLAN_CREATED","PLAN_READY",tf=candidate.entry_timeframe,setup=candidate.setup_id,
                   candidate=candidate.id,known=candidate.known_at_msc,plan=plan.id)
            if risk_reason and risk_reason!="READY":
                record("RISK_REJECTED",risk_reason,tf=candidate.entry_timeframe,setup=candidate.setup_id,
                       candidate=candidate.id,known=candidate.known_at_msc)
            shadow_daily=(daily_status(refresh=True) if cfg.get("daily_target_mode")!="OFF" else daily)
            shadow_allowed=not (shadow_daily.get("SHADOW") or {}).get("block_new_entries",False)
            shadow_size=size if simulation_primary else None
            if (cfg["mode"]=="DEMO_AUTO" and not cfg.get("demo_direct") and simulation_ledger is not None
                and size and size.reason=="READY"):
                sim_cfg={**riskcfg,"broker_day_equity_required":False,"broker_day_start_equity":None}
                sim_gate=risk_gate(sim_cfg,tick,info,simulation_account,simulation_ledger,now/1000,
                                   purpose=RiskPurpose.SHADOW_SIMULATION)
                if not sim_gate:
                    shadow_size=broker_size(mt,plan,sim_cfg,info,simulation_account,simulation_ledger)
                    if shadow_size.reason=="READY":
                        from .position_sizing import style_cost_gate
                        if style_cost_gate(mt,plan,sim_cfg,info,bid,ask,shadow_size.volume,now):
                            shadow_size=None
            if (cfg["mode"]=="SHADOW" or (cfg["mode"]=="DEMO_AUTO" and not cfg.get("demo_direct")) or self.research_style) and shadow_size and shadow_size.reason=="READY" and shadow_allowed:
                slip=float(cfg["cost_model"]["slippage_ticks"])*float(info.trade_tick_size)
                result=self.book.start(plan,shadow_size,now,cohort,slip,riskcfg.get("max_daily_entries",5),
                                "DEMO_SPREAD_ONLY" if cfg["cost_model"].get("demo_assumption") else "VERIFIED_COSTS",
                                style_binding=style_binding,quote={"bid":bid,"ask":ask})
                output["shadow_result"]=asdict(result)
                record(result.state,result.reason,tf=candidate.entry_timeframe,setup=candidate.setup_id,
                       candidate=candidate.id,known=candidate.known_at_msc,transition=result.journey_id or candidate.id,
                       plan=plan.id,journey=result.journey_id)
                if cfg["mode"]=="SHADOW":output.update(state=result.state,reason=result.reason)
            elif cfg["mode"]=="SHADOW":
                reason=((shadow_daily.get("SHADOW") or {}).get("state") if not shadow_allowed
                        else (output.get("risk") or {}).get("reason"))
                output["shadow_result"]={"state":"SHADOW_WAIT","reason":reason or "RISK_NOT_READY"}
                output.update(state="SHADOW_WAIT",reason=reason or "RISK_NOT_READY")
            if cfg["mode"]=="DEMO_AUTO" and self.running and not self.real and not self.research_style:
                approved=strategy_versions.demo_eligible(self.store,*key,cfg)
                target_blocked=bool((daily.get("DEMO") or {}).get("block_new_entries",False))
                if not calendar_ok:
                    output.update(state="WAIT",reason=calendar_reason)
                elif target_blocked:
                    output.update(state="WAIT",reason=(daily["DEMO"]["state"]))
                entry_confirmed=(bool(candidate.entry_confirmation_id and candidate.confirmation_policy_version)
                    and rt.status in ("TRIGGERED","CONFIRMED") if candidate.scalp_variant else
                    rt.status=="CONFIRMED" and bool(reaction.get("closed_signal_id")))
                if target_blocked or not calendar_ok:
                    pass
                elif native_selected and not native_check(self.native_context,now,candidate.direction,
                                                          self.armed and self.running)[0]:
                    output.update(state="WAIT",reason=native_check(self.native_context,now,candidate.direction,
                                                                  self.armed and self.running)[1])
                elif not (approved and quote_matches and size and size.reason=="READY" and entry_confirmed and execute):
                    output["reason"]=("VERSION_NOT_ELIGIBLE" if not approved else
                        "ENTRY_CONFIRMATION_REQUIRED" if not entry_confirmed else
                        (output.get("risk") or {}).get("reason","PLAN_NOT_READY") if not size or size.reason!="READY"
                        else "QUOTE_CHANGED" if not quote_matches else "EXECUTOR_UNAVAILABLE")
                else:
                    # Broker sizing and permissions must be recomputed against the
                    # actual verified Demo account. Simulation values never reach execute.
                    broker_cfg={**riskcfg,"broker_day_equity_required":cfg.get("daily_target_mode")!="OFF",
                                "broker_day_start_equity":broker_day_start}
                    actual_ledger={**broker_ledger,"broker_verified":demo_verified}
                    broker_error=risk_gate(broker_cfg,tick,info,broker_account,actual_ledger,now/1000,
                                           purpose=RiskPurpose.BROKER_DEMO_PREFLIGHT)
                    broker_sized=None if broker_error else broker_size(mt,plan,broker_cfg,info,broker_account,actual_ledger)
                    if not broker_error and broker_sized.reason!="READY":broker_error=broker_sized.reason
                    if broker_error:
                        output.update(state="WAIT",reason=broker_error)
                        self.publish(slot,key,stream,epoch,display_generation,cfg,output,now)
                        return
                    def valid():
                        current=self.store.config(*key)
                        command=self.store.command(*key)
                        from .session_calendar import calendar_status,calendar_gate
                        stamp=int(time.time()*1000)
                        live_calendar,detail=calendar_status(account_key,symbol,stamp,binding=calendar_binding)
                        if native_selected:
                            template=market.read(slot,"calendar-template",{}) or {}
                            fresh,_=native_context(template,calendar_binding,account_key,symbol,stamp,
                                dated=live_calendar,dated_status=native_dated_status(detail,calendar_binding,account_key,symbol))
                            calendar_valid=bool(fresh and self.native_context and
                                fresh.evidence_id==self.native_context.evidence_id and
                                native_check(fresh,stamp,candidate.direction,self.armed and self.running)[0])
                        else:
                            calendar_valid,_,_=calendar_gate(live_calendar,stamp)
                            calendar_valid=bool(calendar_valid and calendar and live_calendar and
                                                live_calendar.revision==calendar.revision)
                        return (current["revision"]==cfg["revision"] and current["mode"]=="DEMO_AUTO" and
                                command and command["nonce"]==self.nonce and command["revision"]==cfg["revision"] and
                                command["action"]=="START" and
                                self.running and self.armed and calendar_valid and
                                rt.status in ("TRIGGERED","CONFIRMED")
                                and rt.zone.id==candidate.zone_id and int(time.time()*1000)<candidate.expires_at_msc
                                and strategy_versions.demo_eligible(self.store,*key,cfg)
                                and (not style or not daily_status()["DEMO"]["block_new_entries"]))
                    def before_send():
                        return (valid() and (not style or not daily_status(
                            refresh=cfg.get("daily_target_mode")!="OFF",
                            broker_refresh=cfg.get("daily_target_mode")!="OFF")["DEMO"]["block_new_entries"]))
                    valid.before_send=before_send
                    if plan.setup_id not in self.attempted:
                        result=execute(plan,broker_sized,broker_cfg,valid)
                        if result not in (None,"POSITION_OPEN","PREFLIGHT_QUOTE_CHANGED"):
                            self.attempted.add(plan.setup_id)
                        output["state"]=result or "WAIT"
                        if result:output["reason"]=result
                        if base.get("_intent_result"):output["broker_result"]=base["_intent_result"](plan)
        except (ValueError,RuntimeError,ArithmeticError) as exc:
            record("PLAN_REJECTED",str(exc),tf=candidate.entry_timeframe,setup=candidate.setup_id,
                   candidate=candidate.id,known=candidate.known_at_msc)
            from .bot_control_state import classify,Action
            waiting=classify(str(exc))==Action.WAIT
            if not waiting:self.pause(slot,str(exc))
            output.update(state="WAIT" if waiting else "BLOCKED",reason=str(exc))
            if plan and base.get("_intent_result"):
                try:output["broker_result"]=base["_intent_result"](plan)
                except Exception:pass
        self.publish(slot,key,stream,epoch,display_generation,cfg,output,now)

    def compare_styles(self, arguments):
        """Three isolated shadow books share each native read within this worker cycle."""
        from .trading_styles import TradingStyle
        from .learning_engine import all_rows
        from .style_research import summarize
        read=arguments["read"]; memo={}
        def shared(tf,start,count):
            key=(tf,start,count)
            if key not in memo:memo[key]=read(tf,start,count)
            return memo[key]
        arguments={**arguments,"read":shared,"execute":None}
        summaries={}
        for style in TradingStyle:
            name=style.value
            if name not in self.comparisons:
                self.comparisons[name]=BotRuntime(real=self.real,store=self.store,research_style=name,writer=self.writer)
                self.comparisons[name].cache=self.cache
            child=self.comparisons[name]
            try:
                child.step(**arguments)
                snap=child.last_snapshot or {}
                row={"state":snap.get("state","WAIT"),"reason":snap.get("reason"),
                     "virtual_equity_start":child.virtual_start,"virtual_ledger":getattr(child.book,"virtual_ledger",None)}
                now=int(time.time()*1000)
                cached=getattr(child,"comparison_metrics",{})
                if now-cached.get("at",0)>30000:
                    key=(arguments["account_key"],arguments["slot"],arguments["symbol"])
                    rows=[r for r in all_rows(self.store,*key,"closed")
                          if r.get("virtual_ledger")==row["virtual_ledger"] and row["virtual_ledger"]
                          and r.get("data_quality")=="COMPLETE" and r.get("initial_risk") and r.get("net_pnl") is not None]
                    rows.sort(key=lambda r:r["closed_at"])
                    child.comparison_metrics={"at":now,**summarize(rows)}
                row["metrics"]={k:v for k,v in getattr(child,"comparison_metrics",{}).items() if k!="at"}
                summaries[name]=row
            except (ValueError,RuntimeError,ArithmeticError,AttributeError) as exc:
                summaries[name]={"state":"WAIT","reason":type(exc).__name__}
        self.comparison_summary=summaries
        return shared

    def scalp_preview(self,c,z,*,key,cached,now,info,bid,ask,frames,calendar,cfg):
        from dataclasses import replace
        from .scalp_replan import may_replan, drift_limit
        if cached:
            original=cached.original_entry
        else:
            ref=self.store.get(*key,"scalp-reference",c.id)
            if not ref:
                self.store.append(*key,"scalp-reference",c.id,
                                  {"reference_price":c.reference_price,"expires_at_msc":c.expires_at_msc})
                ref=self.store.get(*key,"scalp-reference",c.id)
            original=ref["reference_price"]
        if not cached and len(self.plans)>100:
            self.plans={k:v for k,v in self.plans.items() if v.valid_until_msc>now}
            if len(self.plans)>100:raise ValueError("REPLAN_CAPACITY")
        current=ask if c.direction=="BUY" else bid
        decision=may_replan(now_msc=now,expires_at_msc=c.expires_at_msc,zone_active=True,
            confirmation_valid=bool(c.entry_confirmation_id),quote_fresh=True,original_entry=original,
            current_entry=current,allowed_drift=drift_limit(info.trade_tick_size,z.context["median_range"]),
            send_ever_entered=c.setup_id in self.attempted)
        if not decision.allowed:raise ValueError(decision.reason)
        if cached and cached.expected_entry==current and now<cached.valid_until_msc:return cached
        if cached and cached.revision_no>=3:raise ValueError("REPLAN_LIMIT")
        plan=build_plan(c,scope=key[0],slot=key[1],now=now,info=info,bid=bid,ask=ask,
            setup_active=True,zone=z,frames=frames,calendar=calendar,
            cost_model_id=stable_id("cost-model",cfg.get("cost_model")),
            risk_profile_binding=self.binding or "",spread_policy_id=self.spread_policy_id)
        plan=replace(plan,original_entry=original)
        if cached:
            if plan.stop_loss!=cached.stop_loss or plan.take_profit!=cached.take_profit:
                raise ValueError("STRUCTURAL_LEVEL_CHANGED")
            plan=replace(plan,id=stable_id("scalp-plan-revision",cached.id,plan.id),
                         original_entry=original,revision_of=cached.id,revision_no=cached.revision_no+1,
                         revision_reason="QUOTE_CHANGED_REVALIDATED")
        return plan

    @staticmethod
    def strategy_params(slot,base):
        from .strategies import validate_params
        return validate_params(slot,base.get("params",{}))

    def publish(self,slot,key,stream,epoch,generation,cfg,data,now):
        from .execution_diagnostics import execution_diagnostics
        from .bot_control_state import control_state
        from .shadow_ledger import control_state as shadow_state, slot_control_id
        shadow_control=shadow_state(self.store,key,slot_control_id(key)) if cfg["mode"]=="SHADOW" else None
        ledger=getattr(self.book,"virtual_ledger",None)
        unresolved=sum(t.get("position_state") in ("SUSPENDED_NO_FEED","UNRESOLVED_PATH")
                       for t in self.book.open.values()) if self.book else 0
        if cfg["mode"]=="SHADOW":
            self.execution_facts.update(shadow_control_running=shadow_control=="SHADOW_RUNNING",
                shadow_ledger_ready=bool(ledger and not unresolved and getattr(self.book,"ledger_compatible",True)))
        if self.funnel and cfg["mode"] in ("SHADOW","DEMO_AUTO"):
            early={"STALE":"BLOCKED_FEED","BLOCKED":"BLOCKED_PROFILE"}
            reason=data.get("reason")
            if reason and (data.get("state") in early or reason in ("FRAME_UNAVAILABLE","SHADOW_RECOVERY_PENDING",
                    "SHADOW_VIRTUAL_LEDGER_REQUIRED","SHADOW_COHORT_BINDING_CHANGED")):
                stage=("BLOCKED_LEDGER" if "LEDGER" in reason or "RECOVERY" in reason or "COHORT" in reason else
                       "BLOCKED_FEED" if data.get("state")=="STALE" else
                       "ENTRY_WAIT" if reason=="FRAME_UNAVAILABLE" else early.get(data.get("state"),"BLOCKED_PROFILE"))
                self.funnel.record(stage,reason,now=now,version=cfg["version"],
                    style=self.research_style or cfg.get("active_style"),
                    variant=cfg.get("research_entry_variant") or cfg.get("scalp_variant"),
                    profile=self.binding,transition=now//86400000,
                    ledger=getattr(self.book,"virtual_ledger",None),revision=cfg["revision"])
        data={**data,"execution":execution_diagnostics(facts=self.execution_facts,cfg=cfg,
                    data={**data,"symbol":key[2],"updated_at_msc":now},
                    armed=self.armed,running=self.running,real=self.real)}
        data["simulation_equity"]=self.execution_facts.get("simulation_equity")
        data["broker_risk"]=self.execution_facts.get("account_risk")
        data["simulation_risk"]=self.execution_facts.get("simulation_risk")
        blockers=data["execution"]["active_blockers"]
        codes={c["code"] for c in blockers}
        entry_state=("SHADOW_WAIT" if cfg["mode"]=="SHADOW" and blockers else
            "ANALYSIS_ONLY" if cfg["mode"]=="OBSERVE" else
            "RECONCILIATION_REQUIRED" if "RECONCILIATION_REQUIRED" in codes else
            "POSITION_OPEN" if "POSITION_OR_ORDER_OPEN" in codes else
            "WAIT_RISK" if codes & {"DRAWDOWN_LIMIT","DAILY_LOSS_LIMIT","FREE_MARGIN_LIMIT"} else
            "WAIT_CALENDAR" if "CALENDAR_UNVERIFIED" in codes else
            "WAIT_KPI" if "DAILY_TARGET" in codes else
            "WAIT_SPREAD" if "SPREAD_LIMIT" in codes else
            "WAITING_SETUP" if "SETUP_INVALIDATED" in codes else
            "WAITING_CONFIRMATION" if "ENTRY_CONFIRMATION_REQUIRED" in codes else
            "WAIT_RISK" if blockers else "READY_FOR_PREFLIGHT")
        snap={**data,"slot":slot,"symbol":key[2],"account_key":key[0],"stream_id":stream,"stream_epoch":epoch,
              "generation":generation,"config_revision":cfg["revision"],"mode":cfg["mode"],"policy":cfg["policy"],
              "setup_timeframe":cfg["setup_timeframe"],"context_timeframes":cfg["context_timeframes"],
              "instrument_binding":self.binding,
              "armed":self.armed,"running":self.running,
              "control_state":self.control_phase if not self.armed else control_state(self.armed,self.running),
              "stop_reason":self.stop_reason,"entry_state":entry_state,"active_blockers":blockers,
              "spread_snapshot":self.execution_facts.get("spread_details"),
              "calendar_verification":self.calendar_status if hasattr(self,"calendar_status") else "MISSING",
                "session_policy":cfg.get("session_policy","STRICT_DATED"),
                "native_session":self.native_context.public(now) if self.native_context and
                    self.native_context.session_at(now) else None,
              "execution_id":stable_id("bot-execution",key,stream,epoch,cfg["revision"],self.nonce),
              "session_nonce":self.nonce if not self.real else None,
              "shadow_nonce":self.nonce if cfg["mode"]=="SHADOW" else None,
              "shadow_control":shadow_control,"shadow_runtime_version":"3.6.1",
              "shadow_cycle_metrics":cycle_summary(self),
              "shadow_ledger_ref":ledger,"shadow_unresolved_positions":unresolved,
              "shadow_last_verified_tick_msc":max((t.get("last_verified_tick_msc",0) for t in self.book.open.values()),default=None)
                  if self.book else None,
              "shadow_cost_model":cfg.get("cost_model") if cfg["mode"]=="SHADOW" else None,
              "updated_at_msc":now,"real_read_only":self.real}
        self.last_snapshot=snap
        if self.research_style:
            return
        if cfg.get("active_style"):
            snap.update(trading_style=cfg["active_style"],style_version=cfg.get("style_version"),
                        management_policy_version=cfg.get("management_policy_version"))
            if cfg.get("scalp_variant"):snap["context_timeframes"]=["M15"]
            management=self.management_status if self.running else {"status":"MANAGEMENT_PAUSED","positions":[]}
            positions=list(management.get("positions",[]))
            if self.book:
                positions.extend({"position_id":t["id"],"opened_at_msc":t["opened"],
                    "max_hold_until_msc":t.get("max_hold_until_msc"),"session_cutoff_msc":t.get("session_cutoff_msc"),
                    "entry":t["entry"],"original_sl":t.get("original_sl"),"current_sl":t["sl"],"tp":t["tp"],
                    "direction":t["direction"],"style":t.get("trading_style"),"mode":"SHADOW"}
                    for t in self.book.open.values() if t.get("trading_style"))
            snap["position_management"]={**management,"positions":positions,"policy_version":cfg.get("management_policy_version")}
            if now-self.management_events_at>=2000:
                self.management_events=self.store.page(*key,"management-intent",20)["rows"]
                self.management_events_at=now
            snap["management_events"]=self.management_events
        if cfg.get("compare_styles"):snap["style_comparison"]=self.comparison_summary
        scanner=[{"timeframe":r.get("timeframe"),"state":r.get("state"),"reason":r.get("reason"),
                  "candidate_id":(r.get("candidate") or {}).get("id"),"conditions":r.get("conditions",[])}
                 for r in data.get("scanner",[])]
        scanner_state=[(r["timeframe"],r["state"],r["reason"],r["candidate_id"],
                        [(c.get("id"),c.get("passed")) for c in r["conditions"]]) for r in scanner]
        execution_state=(data["execution"]["reason"],
            [(c["code"],c["passed"]) for c in data["execution"]["checks"] if c["required"]],
            data["execution"].get("broker_result"))
        decision=(key,stream,epoch,cfg["revision"],data.get("state"),data.get("reason"),
                  (data.get("risk") or {}).get("reason"),(data.get("plan") or {}).get("id"),
                  (data.get("zone") or {}).get("id"),stable_id("scanner",scanner_state),
                  stable_id("execution",execution_state),self.armed,self.running)
        if decision!=self.last_decision and (not self.real or cfg["revision"]):
            uid=stable_id("bot-decision",decision,now)
            self.store.append(*key,"decision",uid,{"time":now,"state":data.get("state"),
                "reason":data.get("reason"),"risk_reason":(data.get("risk") or {}).get("reason"),
                "plan_id":(data.get("plan") or {}).get("id"),"zone_id":(data.get("zone") or {}).get("id"),
                "scanner":scanner,"mode":cfg["mode"],"revision":cfg["revision"],
                "trading_style":cfg.get("active_style"),"rejected_candidates":data.get("rejected_candidates",[]),
                "execution":data["execution"],"daily_target":data.get("daily_target"),
                "armed":self.armed,"running":self.running})
            self.last_decision=decision
        # Limit IPC writes to one per second, except transitions.
        signature=(decision,self.nonce)
        if signature!=self.last_output or now-self.last_publish>=1000:
            market.write(slot,"bot",snap)
            self.last_output=signature;self.last_publish=now
