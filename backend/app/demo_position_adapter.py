"""Demo-only position adapter. Durable intents precede any broker mutation."""
from datetime import datetime, timezone, timedelta
import json
import time
from .analysis_trace import stable_id
from .position_sizing import D
from .position_manager import (ManagementSnapshot, decide_management, observed_structure,
                               structural_stop_allowed, split_volume)
from .trading_styles import MANAGEMENT_VERSION


def pending_management(store, scope, slot, symbol):
    with store.db() as c:
        intents=c.execute("SELECT id,payload FROM records WHERE scope=? AND slot=? AND symbol=? AND kind='management-intent'",
                          (scope,slot,symbol)).fetchall()
        results=c.execute("SELECT payload FROM records WHERE scope=? AND slot=? AND symbol=? AND kind='management-result'",
                          (scope,slot,symbol)).fetchall()
    terminal={"CANCELLED","CHECK_REJECTED","ALREADY_CLOSED","RECONCILED"}
    done={r["intent_id"] for row in results if (r:=json.loads(row[0])).get("state") in terminal}
    return [(row["id"],json.loads(row["payload"])) for row in intents if row["id"] not in done]


def reconcile_management(mt, store, scope, slot, symbol, magic):
    """Resolve only from matching broker deals. An uncertain send is never retried."""
    for uid,row in pending_management(store,scope,slot,symbol):
        with store.db() as c:
            results=c.execute("SELECT payload FROM records WHERE scope=? AND slot=? AND symbol=? AND kind='management-result'",
                              (scope,slot,symbol)).fetchall()
        sending=any((r:=json.loads(x[0])).get("intent_id")==uid and r.get("state")=="SENDING" for x in results)
        if not sending:
            if int(time.time()*1000)-row["time"]<30000:continue
            state="CANCELLED";extra={}
        else:
            start=datetime.fromtimestamp((row["time"]-60000)/1000,timezone.utc)
            deals=mt.history_deals_get(start,datetime.now(timezone.utc)+timedelta(seconds=1))
            if deals is None:continue
            matches=[d for d in deals if int(getattr(d,"position_id",0))==row["position_id"]
                     and d.symbol==symbol and int(d.magic)==int(magic)
                     and d.entry in (mt.DEAL_ENTRY_OUT,mt.DEAL_ENTRY_OUT_BY)
                     and getattr(d,"comment","")=="M"+uid[:22]]
            if not matches:continue
            closed=sum((D(d.volume) for d in matches),D(0))
            if closed!=D(row["before_volume"]):continue
            state="RECONCILED";extra={"deal_ids":[int(d.ticket) for d in matches]}
        store.append(scope,slot,symbol,"management-result",stable_id("management-result",uid,state),
                     {"intent_id":uid,"state":state,**extra})


def owned_position(mt, intents, *, scope, slot, symbol, magic, position):
    """Resolve one position to one linked opening intent and its complete deal history."""
    pid=int(getattr(position,"identifier",0) or 0)
    if not pid or position.symbol!=symbol or int(position.magic)!=int(magic):
        return None
    with intents.db() as c:
        links=c.execute("""SELECT l.intent_id,l.payload,i.request,i.result,i.status,i.created
          FROM intent_links l JOIN intents i ON i.id=l.intent_id
          WHERE l.account_key=? AND l.slot=? AND l.symbol=?""",(scope,slot,symbol)).fetchall()
    matches=[]
    for link in links:
        plan=json.loads(link["payload"])
        if (link["status"] not in ("FILLED","RECONCILED") or plan.get("trading_style") not in
                ("SCALPING","INTRADAY","SWING") or plan.get("management_policy_version")!=MANAGEMENT_VERSION):
            continue
        req=json.loads(link["request"]);result=json.loads(link["result"]) if link["result"] else {}
        if int(getattr(position,"time_msc",0) or 0) and link["created"]*1000>int(position.time_msc)+60000:
            continue
        begin=datetime.fromtimestamp(link["created"]-60,timezone.utc)
        deals=mt.history_deals_get(begin,datetime.now(timezone.utc)+timedelta(seconds=1))
        if deals is None:return None
        rows=[d for d in deals if int(getattr(d,"position_id",0))==pid]
        ins=[d for d in rows if d.entry==mt.DEAL_ENTRY_IN]
        outs=[d for d in rows if d.entry in (mt.DEAL_ENTRY_OUT,mt.DEAL_ENTRY_OUT_BY)]
        if not ins or len(ins)+len(outs)!=len(rows):continue
        # Netting additions from another strategy or manual trading invalidate ownership.
        if any(d.symbol!=symbol or int(d.magic)!=int(magic) for d in rows):continue
        if not all((getattr(d,"comment","")==req.get("comment") or
                    (result.get("deal") and int(d.ticket)==int(result["deal"]))) for d in ins):continue
        try:
            remaining=sum((D(d.volume) for d in ins),D(0))-sum((D(d.volume) for d in outs),D(0))
            if remaining<=0 or abs(remaining-D(position.volume))>D("0.00000001"):continue
        except ValueError:continue
        opened=min(int(d.time_msc) for d in ins)
        if opened<=0:continue
        matches.append({"intent_id":link["intent_id"],"plan":plan,"opened":opened,"position_id":pid,
                        "remaining":str(remaining),"deal_ids":[int(d.ticket) for d in rows]})
    return matches[0] if len(matches)==1 else None


def manage_demo(mt, *, cfg, scope, slot, symbol, magic, frames, calendar, quote, info,
                valid, verify_session, normalize_tick, store, intents, now):
    """No calls are made for real accounts, paused sessions, or unowned positions."""
    from .demo_worker import require_demo, guard
    from . import demo_state as state
    from .demo_cost_assumption import valid_execution
    from .position_sizing import profile_binding
    if not valid():return {"status":"MANAGEMENT_PAUSED","positions":[]}
    if not calendar or not calendar.session_at(now):return {"status":"WAIT_SESSION","positions":[]}
    verify_session();require_demo(mt,cfg)
    reconcile_management(mt,store,scope,slot,symbol,magic)
    positions=mt.positions_get()
    if positions is None:return {"status":"RECONCILIATION_REQUIRED","positions":[]}
    outcomes=[];views=[]
    for position in positions:
        if position.symbol!=symbol or int(position.magic)!=int(magic):continue
        owned=owned_position(mt,intents,scope=scope,slot=slot,symbol=symbol,magic=magic,position=position)
        if not owned:
            outcomes.append("OWNERSHIP_UNVERIFIED");continue
        plan=owned["plan"]
        from dataclasses import asdict
        from .position_manager import position_intent
        snapshot=position_intent(plan,owned["opened"],(plan.get("size") or {}).get("estimated_loss"))
        store.append(scope,slot,symbol,"position-intent",stable_id("position-intent",scope,owned["intent_id"]),
                     asdict(snapshot))
        if plan.get("trading_style")!=cfg.get("active_style") or plan.get("strategy_version")!=cfg.get("version"):
            outcomes.append("POSITION_POLICY_MISMATCH");continue
        d=1 if position.type==mt.POSITION_TYPE_BUY else -1 if position.type==mt.POSITION_TYPE_SELL else 0
        if d!=(1 if plan["direction"]=="BUY" else -1):continue
        sl,tp=D(position.sl),D(position.tp)
        # A changed or missing protection needs reconciliation before any new entry or action.
        if sl<=0 or tp<=0 or sl!=D(plan["stop_loss"]) or tp!=D(plan["take_profit"]):
            outcomes.append("PROTECTION_UNVERIFIED");continue
        invalid,evidence,proposed=observed_structure(frames,plan["management_timeframes"],d,
                                                     plan.get("setup_invalidation"),owned["opened"],now)
        snap=ManagementSnapshot(str(owned["position_id"]),now,True,True,True,d,position.price_open,sl,tp,
            quote.bid,quote.ask,owned["opened"],owned["opened"]+int(plan["max_hold_seconds"])*1000,
            plan.get("session_cutoff_msc"),invalid,evidence,proposed,
            max(D(info.trade_stops_level),D(info.trade_freeze_level))*D(info.point),D(info.trade_tick_size),False)
        action=decide_management(snap)
        views.append({"position_id":owned["position_id"],"opened_at_msc":owned["opened"],
            "max_hold_until_msc":snap.max_hold_until_msc,"session_cutoff_msc":snap.cutoff_msc,
            "entry":float(position.price_open),"original_sl":plan["stop_loss"],"current_sl":float(sl),
            "tp":float(tp),"direction":plan["direction"],"style":plan["trading_style"],"action":action.reason})
        if action.kind=="HOLD":
            outcomes.append(action.reason);continue
        uid=stable_id("management",scope,slot,symbol,owned["position_id"],plan["id"],action.kind,action.reason,action.evidence_id)
        payload={"position_id":owned["position_id"],"plan_id":plan["id"],"action":action.kind,
                 "reason":action.reason,"evidence_id":action.evidence_id,"before_volume":owned["remaining"],
                 "opened_at_msc":owned["opened"],"time":now,"state":"RESERVED",
                 "price":float(quote.bid if d==1 else quote.ask)}
        if not store.reserve_management(scope,slot,symbol,uid,payload):
            outcomes.append("RECONCILIATION_REQUIRED");continue
        def record(state_name, extra=None):
            store.append(scope,slot,symbol,"management-result",stable_id("management-result",uid,state_name),
                         {"intent_id":uid,"state":state_name,**(extra or {})})
        try:
            if not valid() or not (state.read_strict(slot,"control",{}) or {}).get("enabled"):
                record("CANCELLED");continue
            verify_session();account=require_demo(mt,cfg)
            if not valid_execution(cfg):raise RuntimeError("COST_BINDING_CHANGED")
            current=mt.positions_get(ticket=int(position.ticket))
            if current is None:raise RuntimeError("POSITION_READ_FAILED")
            if not current:record("ALREADY_CLOSED");continue
            if len(current)!=1:raise RuntimeError("POSITION_AMBIGUOUS")
            p=current[0]
            check=owned_position(mt,intents,scope=scope,slot=slot,symbol=symbol,magic=magic,position=p)
            if (not check or check["position_id"]!=owned["position_id"] or check["remaining"]!=owned["remaining"]
                or D(p.sl)!=sl or D(p.tp)!=tp):raise RuntimeError("POSITION_CHANGED")
            q=mt.symbol_info_tick(symbol)
            if q and normalize_tick:q=normalize_tick(q)
            spec=mt.symbol_info(symbol)
            if not q or not spec or not 0<=int(time.time()*1000)-int(q.time_msc)<=int(cfg["max_tick_age_sec"]*1000):
                raise RuntimeError("QUOTE_UNVERIFIED")
            # Closing reduces exposure, but account/terminal permissions and quote must still be verified.
            if not account.trade_allowed or not account.trade_expert or not 0<D(q.bid)<=D(q.ask):
                raise RuntimeError("TRADING_DISABLED")
            if profile_binding(cfg,symbol,scope,spec)!=cfg.get("profile_binding"):
                raise RuntimeError("PROFILE_CHANGED")
            if action.kind=="EXIT_REMAINDER":
                typ=mt.ORDER_TYPE_SELL if d==1 else mt.ORDER_TYPE_BUY
                req={"action":mt.TRADE_ACTION_DEAL,"position":int(p.ticket),"symbol":symbol,
                     "volume":float(p.volume),"type":typ,"price":float(q.bid if d==1 else q.ask),
                     "deviation":10,"magic":int(magic),"comment":"M"+uid[:22],
                     "type_time":mt.ORDER_TIME_GTC,"type_filling":getattr(mt,"ORDER_FILLING_"+cfg["fill_mode"])}
            else:
                raise RuntimeError("ACTION_NOT_ENABLED")
            check_result=mt.order_check(req)
            if check_result is None or check_result.retcode!=0:
                record("CHECK_REJECTED",{"retcode":getattr(check_result,"retcode",None)});continue
            # Reconcile again after order_check, before entering order_send exactly once.
            verify_session();require_demo(mt,cfg)
            latest=mt.positions_get(ticket=int(p.ticket))
            if not latest:record("ALREADY_CLOSED" if latest is not None else "RECONCILIATION_REQUIRED");continue
            if (len(latest)!=1 or int(getattr(latest[0],"identifier",0))!=owned["position_id"]
                or D(latest[0].volume)!=D(p.volume) or D(latest[0].sl)!=sl or D(latest[0].tp)!=tp
                or not valid() or not (state.read_strict(slot,"control",{}) or {}).get("enabled")):
                record("RECONCILIATION_REQUIRED");continue
            record("SENDING")
            try:result=mt.order_send(req)
            except Exception:
                record("RECONCILIATION_REQUIRED");continue
            # Even a successful retcode is provisional until position/deal reconciliation.
            record("RECONCILIATION_REQUIRED",{"retcode":getattr(result,"retcode",None),
                                               "deal":getattr(result,"deal",None)})
            outcomes.append("EXIT_PENDING")
        except (ValueError,RuntimeError,AttributeError,ArithmeticError):
            record("RECONCILIATION_REQUIRED")
            outcomes.append("RECONCILIATION_REQUIRED")
    return {"status":",".join(outcomes) or "NO_OWNED_POSITION","positions":views}
