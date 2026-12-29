"""Causal research replay using the runtime registry, entry scanner and structural planner.

Input is native timeframe OHLC plus observed bid/ask events. OHLC alone cannot
establish reaction or fill order. No broker interface is imported.
"""
from bisect import bisect_right
from functools import lru_cache
from dataclasses import asdict
from types import SimpleNamespace
from .advanced import IDS
from .analysis_trace import stable_id
from .auto_mtf import SetupRegistry
from .data import Candle
from .entry_engine import scan, select
from .candidate_policy import select_choice
from .mtf_market import KnownBar, source_session
from .position_manager import ManagementSnapshot, decide_management, observed_structure
from .position_sizing import D, effective_budget, size_for_budget, style_cost_gate
from .quad_market import TIMEFRAMES
from .session_calendar import parse_calendar
from .strategy_zones import millis
from .trade_plan import build_plan
from .trading_styles import TradingStyle, get_style_policy, policy_frames, style_config
from .style_research import summarize
from .strategies import validate_params


class MemoryReactions:
    def prune(self, *args):pass
    def checkpoints(self, *args):return []
    def append(self, *args):pass


class LinearEstimator:
    ORDER_TYPE_BUY=0
    ORDER_TYPE_SELL=1

    def __init__(self, spec):
        self.unit=D(spec["money_per_price_unit_per_lot"])
        self.margin=D(spec["margin_per_lot"])
        if self.unit<=0 or self.margin<=0:raise ValueError("INVALID_ESTIMATES")

    def order_calc_profit(self, typ, symbol, volume, entry, exit):
        return float((D(exit)-D(entry))*(1 if typ==0 else -1)*D(volume)*self.unit)

    def order_calc_margin(self, typ, symbol, volume, price):
        return float(self.margin*D(volume))


def bar_exit_outcome(candle, direction, stop, target):
    """An OHLC bar touching both levels cannot establish which fill occurred first."""
    if direction not in (-1,1):raise ValueError("INVALID_DIRECTION")
    stop_hit=candle.low<=stop if direction==1 else candle.high>=stop
    target_hit=candle.high>=target if direction==1 else candle.low<=target
    if stop_hit and target_hit:return "AMBIGUOUS"
    return "STOP_LOSS" if stop_hit else "TAKE_PROFIT" if target_hit else "OPEN"


def pack_frames(datasets, calendar, now, delay):
    frames={}
    for tf,series in datasets.items():
        opens, candles=series
        idx=bisect_right(opens,now)-1
        if idx<1:
            frames[tf]={"state":"UNAVAILABLE"};continue
        opening=opens[idx]
        seconds=TIMEFRAMES.get(tf)
        if tf in ("D1","W1"):
            close=lambda t: calendar.bar_close(tf,t,now) if calendar else None
            current_end=calendar.native_bars.get((tf,opening)) if calendar else None
        else:
            close=lambda t: t+seconds*1000 if seconds else None
            current_end=opening+seconds*1000 if seconds else None
        if not current_end or now>=current_end:
            frames[tf]={"state":"UNAVAILABLE"};continue
        prior_end=close(opens[idx-1])
        if prior_end and prior_end>opening:
            frames[tf]={"state":"HISTORY_UNVERIFIED"};continue
        if not prior_end or prior_end+delay>now:
            frames[tf]={"state":"UNAVAILABLE"};continue
        bars=[]
        for j in range(max(0,idx-300),idx):
            end=close(opens[j])
            if end and end+delay<=now:
                bars.append(KnownBar(tf,opens[j],end,end+delay,candles[j],
                    source_session=source_session(calendar,opens[j]),verification_status="SUPPLIED_BID_BARS"))
        if any(b.opened_at_msc<a.closed_at_msc or (b.opened_at_msc>a.closed_at_msc and
                not (calendar and calendar.closed_between(a.closed_at_msc,b.opened_at_msc)))
                for a,b in zip(bars,bars[1:])):
            frames[tf]={"state":"HISTORY_UNVERIFIED"};continue
        if len(bars)<60:
            frames[tf]={"state":"HISTORY_UNVERIFIED"};continue
        frames[tf]={"state":"READY","opening":opening,"bars":tuple(bars),"forming":{}}
    return frames


def replay_styles(*, symbol, datasets, events, spec, costs, calendar_data, equity, risk_mode, risk_value,
                  hard_risk_pct, bar_delay_msc=0, compare_management=False,
                  execution_delay_msc=0, max_quote_age_msc=10000, compare_entry_variants=False):
    """Return twelve independent books. Events must contain observed bid/ask and receipt times."""
    if (not events or len(events)>5000 or bar_delay_msc<0 or not 0<=execution_delay_msc<=60000
        or not 0<max_quote_age_msc<=60000):raise ValueError("OBSERVED_QUOTES_REQUIRED")
    initial=D(equity)
    if initial<=0 or D(hard_risk_pct)<=0 or D(risk_value)<=0 or risk_mode not in ("MONEY","EQUITY_PERCENT"):
        raise ValueError("INVALID_RISK")
    info=SimpleNamespace(trade_tick_size=float(D(spec["tick_size"])),point=float(D(spec["point"])),
        trade_stops_level=int(spec["stops_level"]),trade_freeze_level=int(spec["freeze_level"]),
        volume_min=spec["volume_min"],volume_step=spec["volume_step"])
    if min(info.trade_tick_size,info.point)<=0:raise ValueError("INVALID_SPEC")
    mt=LinearEstimator(spec)
    if not costs.get("verified") and not costs.get("demo_assumption"):raise ValueError("COST_ASSUMPTIONS_REQUIRED")
    if any(D(costs[k])<0 for k in ("commission_per_lot","fee_per_lot","swap_reserve_per_lot","slippage_ticks")):
        raise ValueError("INVALID_COSTS")
    packed={}
    for tf,rows in datasets.items():
        candles=[r if isinstance(r,Candle) else Candle(**r) for r in rows]
        opens=[millis(c.time) for c in candles]
        if any(a>=b for a,b in zip(opens,opens[1:])):raise ValueError("UNSORTED_BARS")
        packed[tf]=(opens,candles)
    quotes=[];last=last_received=0
    for e in events:
        stamp,received=int(e["tick_msc"]),int(e["received_at_msc"])
        bid,ask=D(e["bid"]),D(e["ask"])
        if stamp<=last or received<stamp or received<last_received or bid<=0 or ask<bid:
            raise ValueError("INVALID_QUOTE_SEQUENCE")
        quotes.append((stamp,received,float(bid),float(ask)));last=stamp;last_received=received
    calendar=parse_calendar(calendar_data,"research",symbol,quotes[-1][1]) if calendar_data else None
    # Frame content changes at bar/availability boundaries, not on every quote.
    boundaries=set()
    delay=int(bar_delay_msc)
    for tf,(opens,_) in packed.items():
        boundaries.update(opens)
        seconds=TIMEFRAMES.get(tf)
        if seconds:
            boundaries.update(t+seconds*1000 for t in opens)
            boundaries.update(t+seconds*1000+delay for t in opens)
    if calendar:
        boundaries.update((calendar.known_at_msc,calendar.coverage_start_msc,calendar.coverage_end_msc))
        boundaries.update(end+delay for end in calendar.native_bars.values())
        boundaries.update(calendar.native_bars.values())
    boundaries=sorted(boundaries)
    representative={}
    @lru_cache(maxsize=64)
    def cached_frames(bucket):return pack_frames(packed,calendar,representative[bucket],delay)
    def frames_at(now):
        bucket=bisect_right(boundaries,now)
        representative[bucket]=now
        return cached_frames(bucket)
    from .method_entries import VARIANTS, discover_setups, hybrid_setups
    from .method_runtime import confirmed_choice
    @lru_cache(maxsize=128)
    def cached_setups(slot,variant,tf,available_at):
        # This cache is populated from the frame visible at the current quote.
        frame=research_frames[tf]
        return discover_setups(slot,variant,tf,frame["bars"],available_at,info.point)
    research_frames={}
    def research_setups(slot,variant,tf,frames,now):
        frame=frames.get(tf,{})
        if frame.get("state")!="READY" or not frame.get("bars"):return []
        research_frames[tf]=frame
        stamp=frame["bars"][-1].available_at_msc
        if slot!="hybrid":return cached_setups(slot,variant,tf,stamp)
        children=[s for method in ("wyckoff","smc","elliott") for v in VARIANTS[method]
                  for s in cached_setups(method,v,tf,stamp)]
        return hybrid_setups(variant,children,tf,now,2*TIMEFRAMES[tf]*1000)
    results=[]
    for slot in IDS:
        cohorts=((style,variant) for style in TradingStyle
                 for variant in ((None,*VARIANTS[slot]) if compare_entry_variants else (None,)))
        for style,variant in cohorts:
            p=get_style_policy(style)
            params=validate_params(slot,{})
            registry=SetupRegistry(MemoryReactions())
            balance=initial;position=None;trades=[];skips={};attempted=set();entries=[];pending=None
            coverage={"quotes":len(quotes),"fresh_in_session":0,"frames_ready":0,"selected_candidates":0,
                      "simulated_entries":0,"incomplete_paths":0}
            ledger_unverified=False
            for quote_index,(stamp,now,bid,ask) in enumerate(quotes):
                if position and quote_index and stamp-quotes[quote_index-1][0]>max_quote_age_msc:
                    position["gap"]=True
                if now-stamp>max_quote_age_msc:
                    if position:position["gap"]=True
                    skips["STALE_QUOTE"]=skips.get("STALE_QUOTE",0)+1;pending=None;continue
                if not calendar or not calendar.session_at(now):
                    if position:position["gap"]=True
                    reason="CALENDAR_UNVERIFIED_OR_CLOSED";skips[reason]=skips.get(reason,0)+1;pending=None;continue
                coverage["fresh_in_session"]+=1
                frames=frames_at(now)
                if position:
                    d=position["direction"];price=bid if d==1 else ask
                    sl,tp=position["sl"],position["tp"]
                    move=(price-position["entry"])*d
                    position["mae"]=min(position["mae"],move);position["mfe"]=max(position["mfe"],move)
                    reason="STOP_LOSS" if (price-sl)*d<=0 else "TAKE_PROFIT" if (price-tp)*d>=0 else None
                    if not reason:
                        invalid,evidence,_=observed_structure(frames,p.management_tfs,d,position["invalidation"],
                                                             position["opened"],now)
                        decision=decide_management(ManagementSnapshot(position["id"],now,True,True,
                            bool(calendar and calendar.covers(now)),d,position["entry"],sl,tp,bid,ask,
                            position["opened"],position["deadline"],position["cutoff"],invalid,evidence))
                        if decision.kind=="EXIT_REMAINDER":reason=decision.reason
                    if reason:
                        if position.get("gap"):
                            trades.append({"id":position["id"],"candidate_id":position["candidate_id"],
                                "opened":position["opened"],"closed_at":now,"exit_reason":"PATH_UNVERIFIED",
                                "net_pnl":None,"initial_risk":str(position["risk"]),"data_quality":"INCOMPLETE"})
                            coverage["incomplete_paths"]+=1;ledger_unverified=True
                            position=None;continue
                        slip=D(costs["slippage_ticks"])*D(info.trade_tick_size)
                        exit_price=D(price)-d*slip
                        fee=(D(costs["commission_per_lot"])+D(costs["fee_per_lot"]))*position["volume"]
                        swap=D(costs["swap_reserve_per_lot"])*position["volume"]
                        net=(exit_price-D(position["entry"]))*d*position["volume"]*mt.unit-fee-swap
                        balance+=net
                        trades.append({"id":position["id"],"candidate_id":position["candidate_id"],
                            "opened":position["opened"],"closed_at":now,"exit_reason":reason,
                            "net_pnl":str(net),"initial_risk":str(position["risk"]),
                            "mae_observed":position["mae"],"mfe_observed":position["mfe"],
                            "cost_to_reward":position["cost_to_reward"],"data_quality":"COMPLETE"})
                        position=None
                if ledger_unverified:
                    skips["LEDGER_UNVERIFIED"]=skips.get("LEDGER_UNVERIFIED",0)+1;continue
                context_tfs=("M15",) if variant and style==TradingStyle.SCALPING else p.context_tfs
                if not all(frames.get(t,{}).get("state")=="READY" for t in context_tfs):pending=None;continue
                coverage["frames_ready"]+=1
                matrix,votes,setups,active=registry.update(slot=slot,account="research",symbol=symbol,
                    stream="replay",epoch=0,revision=0,params=params,
                    point=info.point,frames=frames,context_tfs=p.context_tfs,setup_tfs=p.setup_tfs,
                    now=now,source=stamp,price=bid,basis="bid",style=style.value,namespace="replay")
                if position:pending=None;continue
                choices=[]
                if variant:
                    context_tf="M15" if style==TradingStyle.SCALPING else None
                    for tf in p.setup_tfs:
                        for setup in research_setups(slot,variant,tf,frames,now):
                            d=1 if setup.direction=="BUY" else -1
                            opposed=(matrix.get(context_tf,{}).get("direction")==-d if context_tf else
                                     any(x.get("direction")==-d for x in matrix.values()))
                            if opposed:continue
                            for etf in p.entry_tfs:
                                choice,_=confirmed_choice(setup,etf,frames.get(etf,{}),now,bid,ask,symbol,
                                                          style.value,p.version,context_tf,matrix)
                                if choice:choices.append(choice)
                for tf,engine,rt in (() if variant else active):
                    if rt.status not in ("TRIGGERED","CONFIRMED"):continue
                    z=rt.zone;d=1 if z.direction=="BUY" else -1
                    if d not in votes or -d in votes:continue
                    event=next((e for e in reversed(engine.events) if e["zone_id"]==z.id and e["phase"]=="TRIGGERED"),None)
                    if not event:continue
                    reaction={"status":rt.status,"triggered_at_msc":rt.triggered_at_msc,"id":event["id"],
                              "closed_signal_id":rt.closed_signal_id}
                    cfg={**style_config(style),"setup_timeframe":tf,"_style":style.value,"_style_version":p.version,
                         "_auto_v2":True,"_lookback":3,"_tick_size":info.trade_tick_size,
                         "_params":params}
                    rows=scan(slot=slot,symbol=symbol,zone=z,reaction=reaction,frames=frames,config=cfg,now=now,bid=bid,ask=ask)
                    candidate=select(rows)
                    if candidate:choices.append((candidate,z,reaction,rows,cfg,rt))
                chosen=select_choice(choices,votes)
                if not chosen:pending=None;continue
                coverage["selected_candidates"]+=1
                candidate,z,_,_,cfg,_=chosen
                if candidate.setup_id in attempted:pending=None;continue
                if pending is None or pending[0]!=candidate.setup_id:pending=(candidate.setup_id,now)
                if now-pending[1]<execution_delay_msc:
                    skips["EXECUTION_DELAY"]=skips.get("EXECUTION_DELAY",0)+1;continue
                try:
                    plan=build_plan(candidate,scope="research",slot=slot,now=now,info=info,bid=bid,ask=ask,
                                    setup_active=True,zone=z,frames=frames,calendar=calendar)
                    budget=effective_budget(equity=balance,user_amount=risk_value,user_mode=risk_mode,
                        hard_loss_pct=hard_risk_pct,remaining_daily_budget=balance*D(hard_risk_pct)/100,
                        remaining_exposure_budget=balance*D(hard_risk_pct)/100)
                    d=1 if plan.direction=="BUY" else -1
                    slip=D(costs["slippage_ticks"])*D(info.trade_tick_size)
                    fees=sum((D(costs[k]) for k in ("commission_per_lot","fee_per_lot","swap_reserve_per_lot")),D(0))
                    gap=D((costs.get("overnight_evidence") or {}).get("gap_reserve_per_lot",0)) if style==TradingStyle.SWING else D(0)
                    def loss(v):return (abs(D(plan.expected_entry)-D(plan.stop_loss))+2*slip)*v*mt.unit+(fees+gap)*v
                    size=size_for_budget(budget=budget,volume_min=spec["volume_min"],volume_max=spec["volume_max"],
                        volume_step=spec["volume_step"],policy_volume_cap=spec["volume_max"],margin_available=balance,
                        estimate_loss=loss,estimate_margin=lambda v:mt.margin*v,max_grid_points=1000)
                    gate_cfg={"cost_model":costs,"overnight_evidence":costs.get("overnight_evidence")}
                    if style==TradingStyle.SCALPING:
                        session=calendar.session_at(now)
                        samples={t:(a-b)/((a+b)/2)*10000 for t,r,b,a in
                            quotes[max(0,quote_index-10000):quote_index]
                            if session.start_msc<=t<now and now-t<=900000 and r-t<=max_quote_age_msc}
                        values=sorted(samples.values())
                        scope=stable_id("replay-spread",symbol)
                        fp=stable_id("replay-spread-spec",symbol,str(info.point),str(info.trade_tick_size))
                        gate_cfg["_replay_spread_binding"]={"spread_scope":scope,"fingerprint":fp}
                        if values:
                            gate_cfg["spread_observations"]={"count":len(values),"scope":scope,"fingerprint":fp,
                                "source":"OBSERVED_BID_ASK","coverage_ms":max(samples)-min(samples),
                                "p95_bps":values[min(len(values)-1,(len(values)*95+99)//100-1)],
                                "session_start_msc":session.start_msc,"session_end_msc":session.end_msc,
                                "observed_at_msc":now,"last_tick_msc":max(samples)}
                    reason=size.reason if size.reason!="READY" else style_cost_gate(mt,plan,gate_cfg,
                        info,bid,ask,size.volume,now_msc=now)
                    if reason:skips[reason]=skips.get(reason,0)+1;continue
                    attempted.add(candidate.setup_id);pending=None
                    gross_reward=abs(D(plan.take_profit)-D(plan.expected_entry))*size.volume*mt.unit
                    cost_estimate=(2*slip*mt.unit+fees+gap)*size.volume
                    position={"id":stable_id("replay",slot,style.value,variant or "BASELINE",candidate.setup_id),"candidate_id":candidate.id,
                        "direction":d,"entry":float(D(plan.expected_entry)+d*slip),"sl":plan.stop_loss,
                        "tp":plan.take_profit,"volume":size.volume,"risk":size.estimated_loss,"opened":now,
                        "deadline":now+p.max_hold_seconds*1000,"cutoff":plan.session_cutoff_msc,
                        "invalidation":plan.setup_invalidation,"mae":0.,"mfe":0.,"gap":False,
                        "cost_to_reward":str(cost_estimate/gross_reward) if gross_reward>0 else None}
                    coverage["simulated_entries"]+=1
                    if compare_management:
                        entries.append({**position,"management_tfs":p.management_tfs})
                except (ValueError,ArithmeticError) as exc:
                    reason=str(exc);skips[reason]=skips.get(reason,0)+1
            comparison={}
            if compare_management:
                from .management_research import replay_management, VARIANTS
                variants={v:[] for v in VARIANTS}
                for entry in entries:
                    for variant,r in replay_management(entry,quotes,frames_at,calendar,info,costs,mt.unit,
                                                        max_quote_age_msc=max_quote_age_msc).items():
                        if r["net_pnl"] is not None:
                            variants[variant].append({**r,"opened":entry["opened"],"initial_risk":entry["risk"]})
                comparison={v:summarize(rows) for v,rows in variants.items()}
            results.append({"method":slot,"style":style.value,"policy":p.version,"entry_variant":variant or "BASELINE",
                "initial_equity":str(initial),
                "final_closed_equity":str(balance),"metrics":summarize(trades),"trades":trades,"skip_reasons":skips,
                "coverage":coverage,"ledger_verified":not ledger_unverified,
                "open_at_end":position is not None,"management_comparison":comparison,"resolution":"OBSERVED_QUOTES",
                "data_quality":"OBSERVED_ONLY","swap_basis":"FULL_RESERVE_PER_LOT",
                "cost_basis":"DEMO_SPREAD_ONLY" if costs.get("demo_assumption") else "SUPPLIED_COSTS"})
    return results
