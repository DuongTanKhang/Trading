"""Reconcile only linked demo intents against broker deals and verified position snapshots."""
from .analysis_trace import stable_id
from .trade_review import reconcile_deals, classify_exit_reason, review
from .position_sizing import D

def observe(store, intents, *, scope, slot, symbol, magic, positions, bid, ask, at, writer=None):
    if positions is None:return
    journeys=store.page(scope,slot,symbol,"journey",200)["rows"]
    owned={r["position_id"]:r for r in journeys if r.get("mode")=="DEMO" and r.get("position_id")}
    for p in positions:
        pid=p.get("identifier") or p.get("ticket")
        if pid not in owned or p.get("symbol")!=symbol or p.get("magic")!=magic:continue
        uid=stable_id("demo-observation",scope,slot,pid,at//2000)
        row={"position_id":pid,"journey_id":owned[pid]["id"],"time":at,"bid":bid,"ask":ask,
             "side":p.get("side"),"open":p.get("price_open"),"sl":p.get("sl"),"tp":p.get("tp")}
        if writer:writer.offer(scope,slot,symbol,uid,row)
        else:store.append(scope,slot,symbol,"observation",uid,row)
    if at//2000%450==0:
        with store.db() as c:
            c.execute("DELETE FROM records WHERE kind='observation' AND created<?",(at-7*86400000,))

def reconcile(store, intents, *, scope, slot, symbol, magic, deals, positions, mt, writer=None):
    if deals is None or positions is None:return
    with intents.db() as c:
        links=c.execute("""SELECT l.intent_id,l.payload,i.request,i.result,i.status FROM intent_links l
          JOIN intents i ON i.id=l.intent_id WHERE l.account_key=? AND l.slot=? AND l.symbol=?""",
          (scope,slot,symbol)).fetchall()
    import json
    for link in links:
        if link["status"] not in ("FILLED","RECONCILED","UNKNOWN"):continue
        plan=json.loads(link["payload"]);request=json.loads(link["request"])
        result=json.loads(link["result"]) if link["result"] else {}
        comment=request.get("comment")
        matches=[d for d in deals if d.get("symbol")==symbol and d.get("magic")==magic and
                 d.get("entry")==getattr(mt,"DEAL_ENTRY_IN",0) and
                 ((comment and d.get("comment")==comment) or (result.get("deal") and d.get("ticket")==result["deal"]))]
        ids={d.get("position_id") for d in matches if d.get("position_id")}
        if len(ids)!=1:continue
        pid=ids.pop()
        tid=stable_id("demo-journey",scope,slot,link["intent_id"])
        common={"intent_id":link["intent_id"],"plan_id":plan["id"],"position_id":pid,
                "setup_id":plan["setup_id"],"candidate_id":plan["candidate_id"],
                "strategy":slot,"version":plan["strategy_version"],"entry_timeframe":plan["entry_timeframe"],
                "mode":"DEMO","bot_owned":True,"cost_basis":plan.get("cost_basis"),
                "trading_style":plan.get("trading_style"),"style_version":plan.get("style_version"),
                "management_policy_version":plan.get("management_policy_version"),
                "setup_timeframe":plan.get("setup_timeframe"),"original_sl":plan.get("stop_loss"),
                "scalp_variant":plan.get("scalp_variant"),"entry_confirmation_id":plan.get("entry_confirmation_id"),
                "confirmation_policy_version":plan.get("confirmation_policy_version"),
                "entry_evidence":plan.get("entry_evidence"),"plan_revision":plan.get("revision_no"),
                "daily_target_state":plan.get("daily_target_state"),
                "take_profit":plan.get("take_profit")}
        store.append(scope,slot,symbol,"journey",tid,{**common,"state":"POSITION_OBSERVED"})
        summary=reconcile_deals(deals,position_id=pid,symbol=symbol,magic=magic,
            entry_in=getattr(mt,"DEAL_ENTRY_IN",0),
            entry_out=(getattr(mt,"DEAL_ENTRY_OUT",1),getattr(mt,"DEAL_ENTRY_OUT_BY",3)))
        if summary.get("state")!="CLOSED" or any(p.get("ticket")==pid or p.get("identifier")==pid or
                                                   p.get("symbol")==symbol for p in positions):
            continue
        close_id=stable_id("demo-close",tid)
        if store.get(scope,slot,symbol,"closed",close_id):continue
        if writer:writer.flush()
        exits=summary["exit_deals"]
        last=max(exits,key=lambda d:d.get("time_msc") or 0,default={})
        risk=(plan.get("size") or {}).get("estimated_loss")
        observations=[]
        cursor=0
        while True:
            page=store.page(scope,slot,symbol,"observation",200,cursor)
            observations.extend(r for r in page["rows"] if r.get("journey_id")==tid)
            cursor=page["next_cursor"]
            if cursor is None:break
        direction=1 if plan["direction"]=="BUY" else -1
        entry=matches[0].get("price")
        opened=min((d.get("time_msc") or 0 for d in matches))
        closed=last.get("time_msc")
        observations=[r for r in observations if closed and opened<=r.get("time",0)<=closed]
        invalid=plan.get("invalidation_level")
        broken=[r["id"] for r in observations if invalid is not None and r.get("bid") and r.get("ask") and
                (r["bid" if direction==1 else "ask"]-invalid)*direction<=0]
        spread=plan.get("entry_spread")
        expanded=[r["id"] for r in observations if spread is not None and r.get("bid") and r.get("ask") and
                  r["ask"]-r["bid"]>max(spread*1.5,spread+(plan.get("tick_size") or 0))]
        tick_size=plan.get("tick_size")
        moves=[(r["bid" if direction==1 else "ask"]-entry)*direction for r in observations
               if entry is not None and r.get("bid") and r.get("ask")]
        trade={**common,"id":close_id,"journey_id":tid,
            "opened":min((d.get("time_msc") or 0) for d in matches),
            "closed_at":last.get("time_msc"),"exit_reason":classify_exit_reason(mt,last.get("reason")),
            "net_pnl":summary["net_pnl"],"initial_risk":risk,"data_quality":summary["data_quality"],
            "deals":summary["deals"],"gap":True,"path_quality":"OBSERVED_ONLY",
            "fill_drift":entry-plan["expected_entry"] if entry is not None and "expected_entry" in plan else None,
            "drift_threshold":2*tick_size if tick_size else None,
            "structure_invalidated":bool(broken),"structure_evidence":broken,
            "spread_expansion":bool(expanded),"spread_evidence":expanded,
            "observed_samples":len(moves),"mae_observed":min([0,*moves]) if moves else None,
            "mfe_observed":max([0,*moves]) if moves else None}
        store.append(scope,slot,symbol,"closed",trade["id"],trade)
        r=review(trade,exit_reason=trade["exit_reason"])
        store.append(scope,slot,symbol,"review",r["id"],r)
        from .demo_learning import record
        record(store,scope,slot,symbol,trade,r)
