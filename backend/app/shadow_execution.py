"""Quote-only simulation. Never imports or calls broker trading APIs."""
from .analysis_trace import stable_id
from .trade_review import review
from dataclasses import dataclass

SHADOW_EXECUTION_VERSION="shadow-execution-3.6"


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
        # A restarted worker cannot reconstruct the missing quote path.
        def rows(kind):
            result=[];cursor=0
            while True:
                page=self.store.page(self.scope,self.slot,self.symbol,kind,200,cursor)
                result.extend(page["rows"]);cursor=page["next_cursor"]
                if cursor is None:return result
        finished={r.get("journey_id") for r in rows("closed")}
        for trade in rows("journey"):
            if trade.get("mode")=="SHADOW" and trade.get("namespace","")==self.namespace and trade["id"] not in finished:
                trade.pop("created",None)
                self._finish(trade["plan_id"],{**trade,"gap":True},"INTERRUPTED",None,None)

    def start(self,plan,size,now,cohort=None,slip_price=0,max_daily_entries=None,cost_basis=None,style_binding=None,quote=None):
        if not getattr(self,"virtual_ledger",None):
            return ShadowStartResult("SHADOW_WAIT","RISK_NOT_READY")
        if not size or size.reason!="READY" or not plan.created_at_msc<=now<plan.valid_until_msc:
            return ShadowStartResult("SHADOW_WAIT","RISK_NOT_READY")
        if plan.id in self.open:return ShadowStartResult("SHADOW_SKIPPED","DUPLICATE_SETUP",self.open[plan.id]["id"])
        tid=stable_id("shadow",self.scope,self.slot,self.symbol,plan.setup_id,plan.strategy_version,
                      *([self.namespace] if self.namespace else []))
        if self.store.get(self.scope,self.slot,self.symbol,"journey",tid):
            return ShadowStartResult("SHADOW_SKIPPED","DUPLICATE_SETUP",tid)
        skipped=stable_id("shadow-skip",tid)
        old_skip=self.store.get(self.scope,self.slot,self.symbol,"skipped",skipped)
        if old_skip:return ShadowStartResult("SHADOW_SKIPPED",old_skip["reason"])
        if max_daily_entries is not None:
            count=cursor=0
            day=now//86400000*86400000
            while True:
                page=self.store.page(self.scope,self.slot,self.symbol,"journey",200,cursor)
                count+=sum(t.get("mode")=="SHADOW" and t.get("version")==plan.strategy_version and
                           t.get("opened",0)>=day for t in page["rows"])
                cursor=page["next_cursor"]
                if cursor is None or any(t.get("created",0)<day for t in page["rows"]):break
            if count>=max_daily_entries:
                self.store.append(self.scope,self.slot,self.symbol,"skipped",skipped,
                    {"setup_id":plan.setup_id,"candidate_id":plan.candidate_id,"version":plan.strategy_version,
                     "reason":"DAILY_ENTRY_CAP","mode":"SHADOW"})
                return ShadowStartResult("SHADOW_SKIPPED","DAILY_ENTRY_CAP")
        if any(t["version"]==plan.strategy_version for t in self.open.values()):
            self.store.append(self.scope,self.slot,self.symbol,"skipped",skipped,
                {"setup_id":plan.setup_id,"candidate_id":plan.candidate_id,"version":plan.strategy_version,
                 "reason":"SHADOW_POSITION_OPEN","mode":"SHADOW"})
            return ShadowStartResult("SHADOW_SKIPPED","SHADOW_POSITION_OPEN")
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
        self.open[plan.id]=trade
        self.store.append(self.scope,self.slot,self.symbol,"journey",trade["id"],trade)
        return ShadowStartResult("SHADOW_OPENED","SIMULATED_FILL_CREATED",tid)

    def interrupt(self):
        for key,t in list(self.open.items()):
            t["gap"]=True
            self._finish(key,t,"INTERRUPTED",None,None)

    def _finish(self,key,t,reason,price,net):
        if self.writer and not self.writer.flush():t={**t,"gap":True}
        if self.writer and self.writer.has_gap(self.scope,self.slot,self.symbol):
            t={**t,"gap":True}
        t={**t,"journey_id":t["id"],"closed_at":__import__("time").time_ns()//1000000,
           "exit_reason":reason,"exit_price":price,"net_pnl":net,
           "data_quality":"COMPLETE" if net is not None and not t["gap"] else "INCOMPLETE"}
        t["id"]=stable_id("shadow-close",t["id"])
        self.store.append(self.scope,self.slot,self.symbol,"closed",t["id"],t)
        r=review(t,exit_reason=reason)
        self.store.append(self.scope,self.slot,self.symbol,"review",r["id"],r)
        self.open.pop(key,None)

    def observe(self,bid,ask,now,profit,frames=None,calendar=None):
        for key,t in list(self.open.items()):
            d=1 if t["direction"]=="BUY" else -1
            price=bid if d==1 else ask
            move=(price-t["entry"])*d
            t["mae_observed"]=min(t["mae_observed"] or 0,move,0)
            t["mfe_observed"]=max(t["mfe_observed"] or 0,move,0)
            if now-t.get("last_observed",0)>=1000:
                t["last_observed"]=now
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
                self._finish(key,{**t,"exit_quote":price},reason,fill,str(net) if net is not None else None)
