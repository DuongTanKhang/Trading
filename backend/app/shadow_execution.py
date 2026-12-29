"""Quote-only simulation. Never imports or calls broker trading APIs."""
from .analysis_trace import stable_id
from .trade_review import review
from dataclasses import dataclass

SHADOW_EXECUTION_VERSION="shadow-execution-3.6.1"
MAX_OBSERVATION_GAP_MS=5000


@dataclass(frozen=True)
class ShadowStartResult:
    state: str
    reason: str
    journey_id: str | None = None

class ShadowBook:
    def __init__(self,store,scope,slot,symbol,writer=None,namespace=""):
        self.store,self.scope,self.slot,self.symbol=store,scope,slot,symbol
        self.writer=writer
        self.open={}
        self.previous=None
        self.namespace=namespace

    def recover(self):
        # A restart is not evidence that the intervening quote path was observed.
        ledger=getattr(self,"virtual_ledger",None)
        if not ledger:return
        def rows(kind):
            result=[];cursor=0
            while True:
                page=self.store.page(self.scope,self.slot,self.symbol,kind,200,cursor)
                result.extend(page["rows"]);cursor=page["next_cursor"]
                if cursor is None:return result
        closed_rows=rows("closed")
        finished={r.get("journey_id") for r in closed_rows if r.get("data_quality")=="COMPLETE" and r.get("net_pnl") is not None}
        incomplete={r.get("journey_id") for r in closed_rows if r.get("data_quality")!="COMPLETE"}
        from .shadow_ledger import checkpoint,checkpoint_id
        for trade in rows("journey"):
            if trade.get("mode")!="SHADOW" or trade.get("virtual_ledger")!=ledger or trade["id"] in finished:continue
            saved=self.store.get(* (self.scope,self.slot,self.symbol),"shadow-checkpoint",checkpoint_id(trade["id"]))
            trade={**trade,**(saved or {})}
            trade.pop("created",None)
            state=trade.get("position_state")
            if trade["id"] in incomplete:
                state="UNRESOLVED_PATH"
            elif state not in ("UNRESOLVED_PATH","SUSPENDED_NO_FEED"):
                state="SUSPENDED_NO_FEED"
            checkpoint(self.store,(self.scope,self.slot,self.symbol),trade,state,"RESTART_PATH_UNVERIFIED")
            self.open[trade["plan_id"]]={**trade,"position_state":state}

    def start(self,plan,size,now,cohort=None,slip_price=0,max_daily_entries=None,cost_basis=None,style_binding=None,quote=None):
        if not getattr(self,"virtual_ledger",None):
            return ShadowStartResult("SHADOW_WAIT","RISK_NOT_READY")
        if not size or size.reason!="READY" or not plan.created_at_msc<=now<plan.valid_until_msc:
            return ShadowStartResult("SHADOW_WAIT","RISK_NOT_READY")
        tid=stable_id("shadow-v2",self.virtual_ledger,plan.setup_id,plan.strategy_version)
        trade={"id":tid,"plan_id":plan.id,"candidate_id":plan.candidate_id,"setup_id":plan.setup_id,
               "shadow_execution_version":SHADOW_EXECUTION_VERSION,
               "strategy":self.slot,"version":plan.strategy_version,"entry_timeframe":plan.entry_timeframe,
               "cohort":cohort,"zone_id":plan.zone_id,"reaction_id":plan.reaction_id,
               "mode":"SHADOW","cost_basis":cost_basis,"direction":plan.direction,"planned_entry":plan.expected_entry,
               "entry":plan.expected_entry+(1 if plan.direction=="BUY" else -1)*slip_price,"slip_price":slip_price,
               "sl":plan.stop_loss,"tp":plan.take_profit,"volume":str(size.volume),
               "initial_risk":str(size.estimated_loss),"opened":now,"bot_owned":True,"gap":False,
               "mae_observed":None,"mfe_observed":None,"path_quality":"OBSERVED_ONLY",
               "virtual_ledger":self.virtual_ledger,"quote":quote,"fill_type":"SIMULATED_FILL",
               "locked_costs":getattr(self,"cost_model",None),"namespace":self.namespace,
               "config_revision":getattr(self,"config_revision",None),
               "profile_binding":getattr(self,"profile_binding",None),
               "time_offset_ms":getattr(self,"time_offset_ms",None),
               "last_verified_tick_msc":now,"last_quote":quote,"watermark_msc":now,
               "risk":{"volume":str(size.volume),"estimated_loss":str(size.estimated_loss),
                       "estimated_margin":str(size.estimated_margin),"effective_budget":str(size.effective_budget)}}
        if plan.trading_style:
            trade.update(trading_style=plan.trading_style,style_version=plan.style_version,
                         management_policy_version=plan.management_policy_version,namespace=self.namespace,
                         management_timeframes=plan.management_timeframes,max_hold_until_msc=now+plan.max_hold_seconds*1000,
                         session_cutoff_msc=plan.session_cutoff_msc,setup_invalidation=plan.setup_invalidation,
                         setup_timeframe=plan.setup_timeframe,
                         scalp_variant=plan.scalp_variant,entry_confirmation_id=plan.entry_confirmation_id,
                         confirmation_policy_version=plan.confirmation_policy_version,entry_evidence=plan.entry_evidence,
                         daily_target_state=plan.daily_target_state,revision_no=plan.revision_no,
                         original_sl=plan.stop_loss,current_sl=plan.stop_loss,style_binding=style_binding)
        from .shadow_ledger import admit
        day=now//86400000*86400000
        reason=admit(self.store,(self.scope,self.slot,self.symbol),self.virtual_ledger,trade,
                     max_daily_entries,day,day+86400000)
        if reason:return ShadowStartResult("SHADOW_SKIPPED",reason,tid)
        self.open[plan.id]=trade
        return ShadowStartResult("SHADOW_OPENED","SIMULATED_FILL_CREATED",tid)

    def interrupt(self):
        from .shadow_ledger import checkpoint
        for key,t in list(self.open.items()):
            if t.get("position_state") in ("SUSPENDED_NO_FEED","UNRESOLVED_PATH"):continue
            t["position_state"]="SUSPENDED_NO_FEED"
            checkpoint(self.store,(self.scope,self.slot,self.symbol),t,"SUSPENDED_NO_FEED","FEED_PATH_UNVERIFIED")

    def _finish(self,key,t,reason,price,net,now):
        if self.writer and not self.writer.flush():t={**t,"gap":True}
        if self.writer and self.writer.has_gap(self.scope,self.slot,self.symbol):
            t={**t,"gap":True}
        t={**t,"journey_id":t["id"],"closed_at":now,
           "position_state":"CLOSED_VERIFIED" if net is not None and not t["gap"] else "UNRESOLVED_PATH",
           "exit_reason":reason,"exit_price":price,"net_pnl":net,
           "data_quality":"COMPLETE" if net is not None and not t["gap"] else "INCOMPLETE"}
        t["id"]=stable_id("shadow-close-v361",t["id"])
        self.store.append(self.scope,self.slot,self.symbol,"closed",t["id"],t)
        r=review(t,exit_reason=reason)
        self.store.append(self.scope,self.slot,self.symbol,"review",r["id"],r)
        from .entry_funnel import EntryFunnel
        EntryFunnel(self.store,(self.scope,self.slot,self.symbol)).record("SHADOW_CLOSED",reason,
            now=now,version=t["version"],style=t.get("trading_style"),ledger=self.virtual_ledger,
            setup=t["setup_id"],candidate=t["candidate_id"],plan=t["plan_id"],journey=t["journey_id"],
            transition=t["journey_id"])
        self.open.pop(key,None)

    def recover_verified_path(self,key,t,now,profit):
        """Replay only an independently sequenced, scoped journal, never raw MT5 history."""
        from .shadow_ledger import checkpoint
        scope=(self.scope,self.slot,self.symbol)
        proof=self.store.get(*scope,"shadow-verified-path",stable_id("shadow-verified-path",t["id"]))
        if not proof or proof.get("source")!="SEQUENCED_TICK_JOURNAL" or not proof.get("source_ref"):
            return False
        start=t.get("last_verified_tick_msc")
        if (not start or proof.get("virtual_ledger")!=self.virtual_ledger or
            proof.get("profile_binding")!=t.get("profile_binding") or
            proof.get("time_offset_ms")!=t.get("time_offset_ms") or
            proof.get("start")!=start or not 0<=now-proof.get("end",0)<=2000):
            return False
        ticks=proof.get("ticks") or []
        anchor=t.get("last_quote") or {}
        if (len(ticks)<2 or len(ticks)>20000 or not anchor or ticks[0][1]!=start or
            ticks[0][2:4]!=[anchor.get("bid"),anchor.get("ask")]):
            return False
        from math import isfinite
        previous_seq,previous_time=ticks[0][:2]
        if t.get("gap") and start>t["opened"]:return False
        for i,row in enumerate(ticks):
            seq,stamp,bid,ask=row[:4]
            if (not all(isfinite(x) for x in (bid,ask)) or not 0<bid<=ask or
                stamp<previous_time or stamp-previous_time>2000 or (i and seq!=previous_seq+1)):
                return False
            if t.get("trading_style"):
                m=(row[4] if len(row)>4 else None) or {}
                if (m.get("policy_version")!=t.get("management_policy_version") or
                    not m.get("calendar_verified") or not m.get("evidence_id")):return False
            previous_seq,previous_time=seq,stamp
        if proof["end"]-previous_time>2000:return False
        t["position_state"]="RECOVERING"
        checkpoint(self.store,scope,t,"RECOVERING","VERIFIED_JOURNAL_REPLAY")
        d=1 if t["direction"]=="BUY" else -1
        exit_event=None
        for row in ticks[1:]:
            _,stamp,bid,ask=row[:4]
            price=bid if d==1 else ask
            reason="STOP_LOSS" if (price-t["sl"])*d<=0 else "TAKE_PROFIT" if (price-t["tp"])*d>=0 else None
            if not reason and t.get("trading_style"):
                from .position_manager import ManagementSnapshot,decide_management
                m=row[4]
                action=decide_management(ManagementSnapshot(t["id"],stamp,True,True,True,d,t["entry"],
                    t["sl"],t["tp"],bid,ask,t["opened"],t["max_hold_until_msc"],
                    t.get("session_cutoff_msc"),bool(m.get("thesis_invalidated")),m["evidence_id"]))
                if action.kind=="EXIT_REMAINDER":reason=action.reason
            if reason:
                exit_event=(stamp,price-d*t.get("slip_price",0),reason)
                break
        t.update(recovery_evidence=proof["source_ref"],position_state="OPEN",gap=False)
        if exit_event:
            stamp,fill,reason=exit_event
            net=profit(t,fill)
            if net is None:
                t.update(position_state="UNRESOLVED_PATH",gap=True)
                checkpoint(self.store,scope,t,"UNRESOLVED_PATH","PNL_ESTIMATE_UNAVAILABLE")
                return False
            self._finish(key,t,reason,fill,str(net),stamp)
        else:
            t.update(last_verified_tick_msc=previous_time,watermark_msc=previous_time,
                     last_quote={"bid":ticks[-1][2],"ask":ticks[-1][3]})
            checkpoint(self.store,scope,t,"OPEN","VERIFIED_JOURNAL_REPLAY")
        return True

    def observe(self,bid,ask,now,profit,frames=None,calendar=None,*,profile=None,verify_profile=False):
        from .shadow_ledger import checkpoint
        for key,t in list(self.open.items()):
            if verify_profile and (not profile or t.get("profile_binding")!=profile):
                if t.get("position_reason")!="PROFILE_BINDING_CHANGED":
                    t["position_state"]="UNRESOLVED_PATH"
                    t["position_reason"]="PROFILE_BINDING_CHANGED"
                    checkpoint(self.store,(self.scope,self.slot,self.symbol),t,"UNRESOLVED_PATH","PROFILE_BINDING_CHANGED")
                continue
            if t.get("position_state") not in ("SUSPENDED_NO_FEED","UNRESOLVED_PATH"):
                last=t.get("last_seen_msc",t.get("last_verified_tick_msc",t["opened"]))
                if now<last or now-last>MAX_OBSERVATION_GAP_MS:
                    t["position_state"]="SUSPENDED_NO_FEED"
                    checkpoint(self.store,(self.scope,self.slot,self.symbol),t,"SUSPENDED_NO_FEED","OBSERVATION_GAP")
                else:t["last_seen_msc"]=now
            if t.get("position_state") in ("SUSPENDED_NO_FEED","UNRESOLVED_PATH"):
                if self.recover_verified_path(key,t,now,profit):
                    if key not in self.open:continue
                    t=self.open[key]
                else:
                    if t.get("position_state")!="UNRESOLVED_PATH":
                        t["position_state"]="UNRESOLVED_PATH"
                        t["recovery_until_msc"]=now
                        checkpoint(self.store,(self.scope,self.slot,self.symbol),t,"UNRESOLVED_PATH","HISTORICAL_PATH_REQUIRED")
                        from .entry_funnel import EntryFunnel
                        EntryFunnel(self.store,(self.scope,self.slot,self.symbol)).record("SHADOW_PATH_UNRESOLVED",
                            "HISTORICAL_PATH_REQUIRED",now=now,version=t["version"],style=t.get("trading_style"),
                            ledger=self.virtual_ledger,setup=t["setup_id"],candidate=t["candidate_id"],
                            plan=t["plan_id"],journey=t["id"],transition=t["id"])
                    continue
            d=1 if t["direction"]=="BUY" else -1
            price=bid if d==1 else ask
            move=(price-t["entry"])*d
            t["mae_observed"]=min(t["mae_observed"] or 0,move,0)
            t["mfe_observed"]=max(t["mfe_observed"] or 0,move,0)
            if now-t.get("last_observed",0)>=1000:
                t["last_observed"]=now
                t.update(last_verified_tick_msc=now,watermark_msc=now,last_quote={"bid":bid,"ask":ask})
                checkpoint(self.store,(self.scope,self.slot,self.symbol),t,"OPEN","QUOTE_OBSERVED")
                uid=stable_id("shadow-observation",t["id"],now//1000)
                row={"journey_id":t["id"],"time":now,"bid":bid,"ask":ask}
                if self.writer:
                    if not self.writer.offer(self.scope,self.slot,self.symbol,uid,row):t["gap"]=True
                else:self.store.append(self.scope,self.slot,self.symbol,"observation",uid,row)
            reason="STOP_LOSS" if (price-t["sl"])*d<=0 else "TAKE_PROFIT" if (price-t["tp"])*d>=0 else None
            if not reason and t.get("trading_style"):
                from .position_manager import ManagementSnapshot,decide_management,observed_structure
                invalid,evidence,_=observed_structure(frames or {},t["management_timeframes"],d,
                                                       t.get("setup_invalidation"),t["opened"],now)
                action=decide_management(ManagementSnapshot(t["id"],now,True,True,
                    bool(calendar and calendar.session_at(now)),d,t["entry"],t["sl"],t["tp"],bid,ask,
                    t["opened"],t["max_hold_until_msc"],t.get("session_cutoff_msc"),invalid,evidence))
                if action.kind=="EXIT_REMAINDER":reason=action.reason
            if reason:
                # profit callback converts the observed close quote to account currency.
                fill=price-d*t.get("slip_price",0)
                net=profit(t,fill)
                if net is None:
                    t.update(position_state="UNRESOLVED_PATH",exit_quote=price,gap=True)
                    checkpoint(self.store,(self.scope,self.slot,self.symbol),t,"UNRESOLVED_PATH","PNL_ESTIMATE_UNAVAILABLE")
                    continue
                self._finish(key,{**t,"exit_quote":price},reason,fill,str(net),now)

    def inspect_history(self, reader, now, offset, profile):
        """Bounded, read-only reconstruction. Results remain separate estimates."""
        from .shadow_recovery import historical_estimate
        if not reader or offset is None:return
        scope=(self.scope,self.slot,self.symbol)
        for t in self.open.values():
            if t.get("position_state")!="UNRESOLVED_PATH":continue
            if t.get("time_offset_ms")!=offset or t.get("profile_binding")!=profile:continue
            start=t.get("last_verified_tick_msc")
            end=t.get("recovery_until_msc")
            if not start or not end or not 0<end-start<=3600000:continue
            cursor=start
            chunks=[]
            while cursor<end:
                stop=min(cursor+60000,end)
                uid=stable_id("shadow-history-chunk",t["id"],cursor,stop,offset)
                saved=self.store.get(*scope,"shadow-history-chunk",uid)
                if saved is None:
                    if now-getattr(self,"last_history_read",0)<30000:return
                    self.last_history_read=now
                    try:
                        ticks=reader(cursor,stop)
                        estimate=historical_estimate(t,ticks,cursor,stop)
                    except (ValueError,RuntimeError,TypeError,OSError):
                        return
                    self.store.append(*scope,"shadow-history-chunk",uid,
                        {"journey_id":t["id"],"start":cursor,"end":stop,"estimate":estimate,
                         "source":"MT5_COPY_TICKS_INFO","quality":"HISTORICAL_ESTIMATE"})
                    return
                chunks.append(saved["estimate"])
                cursor=stop
            uid=stable_id("shadow-history-assessment",t["id"],start,end)
            if not self.store.get(*scope,"shadow-history-assessment",uid):
                self.store.append(*scope,"shadow-history-assessment",uid,{"journey_id":t["id"],
                    "virtual_ledger":self.virtual_ledger,"quality":"HISTORICAL_ESTIMATE",
                    "reason":"COVERAGE_NOT_CERTIFIED","start":start,"end":end,
                    "tick_count":sum(c.get("count",0) for c in chunks),
                    "first_exit_estimate":next((c["first_exit_estimate"] for c in chunks if c.get("first_exit_estimate")),None)})
