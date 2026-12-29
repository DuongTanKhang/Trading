"""Windows market-data-only worker. No execution or account login integration."""
import argparse
import os
import time
from dataclasses import asdict
from pathlib import Path

from . import demo_state as state, quad_market as market
from .account_manager import AccountMode, AccountStore, account_mode, profile_key, terminal_path, atomic
from .advanced import IDS, analyze_with_insight
from .quad_diagnostics import Diagnostics, StageError, sdk
from . import market_portfolio as portfolio
from .signal_insights import SignalStore, build, unavailable
from .strategies import validate_params
from .worker_common import bars_from_rates, stop_requested, utc, worker_lock
from .time_basis_verification import TimeMappedTick, mapped_rates, resolve_entry_time, bot_market_state


class ReadOnlySessionError(RuntimeError):
    def __init__(self, code, checks=None):
        super().__init__(code)
        self.code=code
        self.checks=checks or {}


class RealMarketReader:
    def __init__(self, mt, profile, path):
        self._mt=mt
        self.profile=profile
        self.path=Path(path).resolve()

    def connect(self):
        if not self._mt.initialize(path=str(self.path),timeout=10000,portable=True):
            raise ReadOnlySessionError("INITIALIZATION_FAILED")
        try:return self.verify_session()
        except Exception:
            self.close()
            raise

    def verify_session(self):
        terminal=self._mt.terminal_info()
        account=self._mt.account_info()
        data_path=getattr(terminal,"data_path",None) if terminal else None
        try:login_matches=int(account.login)==int(self.profile["login"]) if account else None
        except (ValueError,TypeError,AttributeError):login_matches=False
        permission=getattr(account,"trade_allowed",None) if account else None
        checks={
            "terminal_connected":bool(terminal and getattr(terminal,"connected",False)),
            "account_present":bool(account),
            "portable_matches":Path(data_path).resolve()==self.path.parent if data_path else None,
            "login_matches":login_matches,
            "server_matches":getattr(account,"server",None)==self.profile["server"] if account else None,
            "real_account":getattr(account,"trade_mode",None)==self._mt.ACCOUNT_TRADE_MODE_REAL if account else None,
            "trade_allowed_false":permission is False if permission is not None else None,
        }
        self.last_checks=checks
        if not checks["terminal_connected"]:raise ReadOnlySessionError("BROKER_DISCONNECTED",checks)
        if not checks["account_present"]:raise ReadOnlySessionError("LOGIN_REQUIRED",checks)
        if checks["portable_matches"] is not True:raise ReadOnlySessionError("PORTABLE_MISMATCH",checks)
        if not checks["login_matches"] or not checks["server_matches"]:
            raise ReadOnlySessionError("ACCOUNT_MISMATCH",checks)
        if not checks["real_account"]:raise ReadOnlySessionError("EXPECTED_REAL_ACCOUNT",checks)
        if checks["trade_allowed_false"] is not True:
            raise ReadOnlySessionError("INVESTOR_READ_ONLY_REQUIRED",checks)
        self._verified_account=account
        return True

    def read_portfolio(self):
        self.verify_session()
        account=self._verified_account
        positions=sdk(self._mt,"POSITIONS_READ",self._mt.positions_get)
        self.verify_session()
        orders=sdk(self._mt,"ORDERS_READ",self._mt.orders_get)
        self.verify_session()
        details=portfolio.account_fields(account)
        return {"portfolio_state":"READY","portfolio_updated_at":time.time(),
                "account_details":details,"balance":details["balance"],"equity":details["equity"],
                "floating_pnl":details["profit"],"currency":details["currency"],
                "positions":len(positions),"positions_data":portfolio.rows(positions,"positions"),
                "orders_data":portfolio.rows(orders,"orders")}

    def get_symbols(self):
        self.verify_session()
        return sdk(self._mt,"CATALOG_LOAD",self._mt.symbols_get)

    def select_symbol(self,symbol):
        self.verify_session()
        info=sdk(self._mt,"SYMBOL_INFO",self._mt.symbol_info,symbol)
        if info.name!=symbol:raise ReadOnlySessionError("SYMBOL_UNAVAILABLE")
        sdk(self._mt,"SYMBOL_SELECT",self._mt.symbol_select,symbol,True)
        return info

    def read_tick(self,symbol):
        self.verify_session()
        return sdk(self._mt,"TICK_LOAD",self._mt.symbol_info_tick,symbol)

    def read_bars(self,symbol,tf,start,count):
        self.verify_session()
        return sdk(self._mt,"CLOSED_BAR_LOAD" if start else "FORMING_BAR_LOAD",
                   self._mt.copy_rates_from_pos,symbol,tf,start,count)

    def calculate_profit(self,*args):
        self.verify_session()
        return sdk(self._mt,"RESEARCH_PROFIT_CALC",self._mt.order_calc_profit,*args)

    def calculate_margin(self,*args):
        self.verify_session()
        return sdk(self._mt,"RESEARCH_MARGIN_CALC",self._mt.order_calc_margin,*args)

    def shadow_ticks(self,symbol,start,end,offset):
        from .shadow_recovery import read_mt5_ticks
        self.verify_session()
        rows=read_mt5_ticks(self._mt,symbol,start,end,offset)
        self.verify_session()
        return rows

    def read_deals(self):
        from datetime import datetime, timedelta, timezone
        self.verify_session()
        end=datetime.now(timezone.utc)
        rows=sdk(self._mt,"RESEARCH_HISTORY_READ",self._mt.history_deals_get,end-timedelta(days=30),end)
        self.verify_session()
        names="ticket time_msc type entry position_id volume commission swap fee symbol".split()
        return [{name:getattr(r,name,None) for name in names} for r in rows]

    def close(self):
        self._mt.shutdown()


def run(slot,profile,store,request_id=None,mt=None,params=None):
    if account_mode(profile)!=AccountMode.REAL_READ_ONLY:
        raise RuntimeError("Market worker requires a REAL_READ_ONLY profile")
    if mt is None:
        import MetaTrader5 as mt
    path=terminal_path(store.read()["terminals"][profile["terminal_id"]]["path"])
    reader=RealMarketReader(mt,profile,path)
    from .time_basis_verification import TimeVerifier, entry_time_check
    time_verifier=TimeVerifier()
    from .instrument_profile import ProfileMonitor, resolved_risk
    profile_monitor=ProfileMonitor()
    research_profile=None
    research_at=0
    telemetry_at=0
    calendar_published_at=0
    calendar_identity=None
    research_request=None
    key=profile_key(profile)
    diag=Diagnostics(slot)
    from .reaction_adapter import AsyncReactionAdapter
    from .strategy_zones import ReactionScope
    from .autonomous_bot import BotRuntime
    from .real_research import ReadOnlyEstimator, research_limits, research_account
    reactions=AsyncReactionAdapter(real=True)
    bot=BotRuntime(real=True)
    epoch=stream=None
    connected=False
    research_day=research_equity=research_peak=None
    selected=chart=forming_time=last_tick=None
    chart_offset=0
    catalog_at=status_at=history_retry=0
    symbols={}
    refresh_seen=None
    sequence=failures=0
    reconnect_seen=(market.read(slot,"reconnect",{}) or {}).get("id")
    params=validate_params(slot,params or {})
    state.command(slot,False)

    def publish(connection,reason=None,extra=None):
        nonlocal status_at
        account_view={}
        if connected and connection=="CONNECTED_MARKET_DATA":
            try:account_view=reader.read_portfolio()
            except ReadOnlySessionError:raise
            except (StageError,TypeError,ValueError) as exc:
                diag.record(exc)
                account_view={"portfolio_state":"UNAVAILABLE"}
        snap={"heartbeat":time.time(),"storage_id":state.storage_id(),"runtime_mode":"WINDOWS_MT5_DEMO",
              "source":"mt5_market_data","account_mode":"REAL_READ_ONLY","account_verified":connected,
              "market_data_verified":connected,"market_connected":connected,"demo_verified":False,
              "connected":connected,"connection_state":connection,"terminal_process":"RUNNING" if connected else "UNKNOWN",
              "state":"READ_ONLY" if connected else "BLOCKED","strategy_state":"READ_ONLY",
              "market_state":"WAITING_FOR_TICK","armed":False,"trade_ready":False,"entry_allowed":False,
              "configured_key":key,"account_key":key if connected else None,"stream_id":stream,
              "stream_epoch":epoch or 0,"switch_request_id":request_id,"catalog_state":"ready" if symbols else "loading",
              "symbol":selected[0] if selected else profile["symbol"],
              "timeframe":selected[1] if selected else profile["timeframe"],"generation":selected[2] if selected else 0,
              "account_alias":profile["label"],"masked_login":"••••"+str(profile["login"])[-4:],
              "broker_server":profile["server"],"reason":reason}
        snap.update(account_view)
        if extra:snap.update(extra)
        state.write(slot,"status",snap)
        status_at=time.time()

    last_verification=None
    def save_verification(code,checks):
        nonlocal last_verification
        fingerprint=(code,tuple(sorted(checks.items())))
        if fingerprint==last_verification:return
        market.write(slot,"real-verification",{
            "time":time.time(),"storage_id":state.storage_id(),"request_id":request_id,
            "reason_code":code,"checks":checks})
        last_verification=fingerprint

    def wait(seconds):
        end=time.monotonic()+seconds
        while not stop_requested() and time.monotonic()<end:time.sleep(min(.25,max(0,end-time.monotonic())))

    try:
        while not stop_requested():
            token=(market.read(slot,"reconnect",{}) or {}).get("id")
            if token!=reconnect_seen:
                reconnect_seen=token
                bot.interrupt(slot)
                reactions.disconnect(int(time.time()*1000))
                connected=False
                publish("RECONNECTING")
                reader.close()
                selected=chart=forming_time=last_tick=None
                symbols={}
                catalog_at=history_retry=0
            try:
                if not connected:
                    reader.connect()
                    save_verification("VERIFIED",reader.last_checks)
                    epoch,stream=market.new_session(slot)
                    connected=True
                    selected=chart=forming_time=last_tick=None
                    symbols={}
                    catalog_at=history_retry=0
                    sequence=0
                    publish("CONNECTED_MARKET_DATA")
                reader.verify_session()
                pending=store.pending(slot)
                if pending and pending["phase"]=="VALIDATING_OLD_ACCOUNT":
                    atomic(state.ROOT/(slot+".switch-validation.json"),
                           {"request_id":pending["request_id"],"generation":pending["generation"],
                            "ok":True,"time":time.time()})
                now=time.time()
                refresh=(market.read(slot,"catalog-refresh",{}) or {}).get("id")
                if not catalog_at or now-catalog_at>=600 or refresh!=refresh_seen:
                    catalog=market.catalog(None,reader.get_symbols())
                    if not catalog:raise ReadOnlySessionError("CATALOG_UNAVAILABLE")
                    reader.verify_session()
                    symbols={s["symbol"]:s for s in catalog}
                    market.write(slot,"catalog",{"account_key":key,"stream_id":stream,"stream_epoch":epoch,
                                                 "updated_at":now,"refresh_id":refresh,"symbols":catalog})
                    catalog_at=now
                    refresh_seen=refresh
                if selected is None:
                    saved=market.read_strict(slot,"active",{}) or {}
                    selected=((saved["symbol"],saved["timeframe"],saved["generation"])
                              if saved.get("account_key")==key and saved.get("symbol") in symbols
                              and saved.get("timeframe") in market.TIMEFRAMES else
                              (profile["symbol"],profile["timeframe"],0))
                req=market.read(slot,"selection",{}) or {}
                ack=market.read(slot,"selection-ack",{}) or {}
                if req and req.get("account_key")==key and req.get("request_id")!=ack.get("request_id"):
                    try:
                        sym,tf=req.get("symbol"),req.get("timeframe")
                        if sym not in symbols or tf not in market.TIMEFRAMES or req.get("generation",0)<=selected[2]:
                            raise ReadOnlySessionError("INVALID_SELECTION")
                        reader.select_symbol(sym)
                        if market.acknowledge(slot,req,"applied",account_key=key):
                            selected=(sym,tf,req["generation"])
                            chart=forming_time=None
                            history_retry=0
                    except Exception:
                        market.acknowledge(slot,req,"rejected","Selection unavailable",key)
                symbol,tf,generation=selected
                if symbol not in symbols:
                    publish("CONNECTED_MARKET_DATA","Symbol unavailable on this account")
                    failures=0
                    wait(1)
                    continue
                info=reader.select_symbol(symbol)
                try:raw_tick=reader.read_tick(symbol)
                except StageError:raw_tick=None
                terminal=mt.terminal_info()
                source_raw=int(getattr(raw_tick,"time_msc",0)) or None
                bot_time=resolve_entry_time(time_verifier,
                    lambda:reader.read_bars(symbol,mt.TIMEFRAME_M1,0,2),
                    account_key=key,login=profile["login"],server=profile["server"],terminal_path=path,
                    data_path=getattr(terminal,"data_path",""),build=getattr(terminal,"build",None),
                    symbol=symbol,tick_ms=source_raw,max_age_ms=10000)
                offset=bot_time.get("time_offset_ms") or 0
                if chart is not None and chart_offset!=offset:
                    chart=forming_time=None
                    history_retry=0
                chart_offset=offset
                tick=TimeMappedTick(raw_tick,offset) if raw_tick else None
                try:forming_rows,bad=market.available_rates(mapped_rates(reader.read_bars(symbol,getattr(mt,"TIMEFRAME_"+tf),0,1),offset))
                except StageError:forming_rows,bad=[],1
                forming=forming_rows[0] if forming_rows and not bad else None
                opening=forming["time"] if forming else None
                if chart is None or opening!=forming_time or history_retry and now>=history_retry:
                    closed=[];events=[]
                    try:
                        raw=mapped_rates(reader.read_bars(symbol,getattr(mt,"TIMEFRAME_"+tf),1,300),offset)
                        closed,rejected=market.available_rates(raw)
                        if forming and closed and closed[-1]["time"]>=forming["time"]:
                            closed=[];rejected+=1
                        new_closed=bool(forming_time is not None and closed and closed[-1]["time"]==forming_time)
                        if rejected:raise RuntimeError("Invalid closed bars")
                        bars=bars_from_rates(raw,info)
                        if not closed or utc(closed[-1]["time"]/1000)!=bars[-1].time:
                            raise RuntimeError("Invalid closed bars")
                        result=analyze_with_insight(bars,slot,params)
                        reactions.safe_closed(ReactionScope(slot,key,symbol,tf,stream,epoch,generation),
                            params,market.finite(info.point),bars,result,opening,new_closed)
                        insight,records=build(result,bars,slot=slot,account_key=key,symbol=symbol,timeframe=tf,
                            params=params,seconds=market.TIMEFRAMES[tf],forming_time=utc(opening/1000) if opening else None,
                            new_bar=new_closed)
                        events=[asdict(e) for e in result.events[-30:]]
                        if insight:
                            reader.verify_session()
                            market.write(slot,"insight",{**insight,"account_key":key,"stream_id":stream,
                                                       "stream_epoch":epoch,"generation":generation})
                            try:SignalStore(state.ROOT/"signals-real.sqlite").save(key,slot,symbol,tf,records)
                            except Exception as exc:diag.record(exc)
                        history_retry=0
                    except (RuntimeError,ValueError,TypeError,IndexError,KeyError) as exc:
                        if isinstance(exc,ReadOnlySessionError):raise
                        closed=[];events=[]
                        market.write(slot,"insight",{**unavailable(slot,symbol,tf,"Closed-bar analysis unavailable"),
                            "account_key":key,"stream_id":stream,"stream_epoch":epoch,"generation":generation})
                        history_retry=now+10
                    forming_time=opening
                    chart={"slot":slot,"symbol":symbol,"timeframe":tf,"generation":generation,
                           "stream_id":stream,"stream_epoch":epoch,"chart_revision":opening or (closed[-1]["time"] if closed else 0),
                           "closed_bars":closed,"events":events}
                    reader.verify_session()
                    market.write(slot,"chart",chart)
                source=int(getattr(tick,"time_msc",0)) or None
                bid=market.finite(getattr(tick,"bid",None));ask=market.finite(getattr(tick,"ask",None))
                observed_now=time.time()
                age=observed_now-source/1000 if source else None
                sane=bool(age is not None and age>=0 and forming and forming["time"]<=source and bid and ask and 0<bid<=ask)
                fresh=bool(sane and age<=10)
                time_check=time_verifier.check(account_key=key,login=profile["login"],server=profile["server"],
                    terminal_path=path,data_path=getattr(terminal,"data_path",""),build=getattr(terminal,"build",None),
                    symbol=symbol,timeframe=tf,now_ms=int(observed_now*1000),tick_ms=source_raw,
                    forming_ms=opening+offset if opening is not None else None,
                    previous_ms=chart["closed_bars"][-1]["time"]+offset if chart["closed_bars"] else None,
                    interval=market.TIMEFRAMES.get(tf),max_age_ms=10000)
                verified=time_check["status"]=="VERIFIED"
                bot_live=bool(bot_time["status"]=="VERIFIED" and bid and ask and 0<bid<=ask)
                market_state="LIVE" if fresh and verified else "TIME_BASIS_UNVERIFIED" if fresh else "STALE" if sane else "WAITING_FOR_TICK"
                tick_data={"bid":bid,"ask":ask,"last":market.finite(getattr(tick,"last",None)),
                           "source_time_msc":source,"raw_source_time_msc":source_raw,"received_at_msc":int(now*1000)}
                fingerprint=(source,bid,ask,tick_data["last"])
                new_tick=last_tick is not None and fingerprint!=last_tick
                last_tick=fingerprint
                sequence+=1
                reader.verify_session()
                try:
                    account=reader._verified_account
                    check=(market.read(slot,"research-check",{}) or {}).get("id")
                    if (not research_profile or research_profile.get("symbol")!=symbol or
                        now-research_at>=30 or check!=research_request):
                        if check!=research_request:profile_monitor.cache.clear()
                        try:deals=reader.read_deals()
                        except StageError:deals=[]
                        research_profile=profile_monitor.update(account_key=key,slot=slot,symbol=symbol,
                            server=profile["server"],info=info,currency=getattr(account,"currency",None),
                            base=research_limits(symbol),deals=deals,fills=[],now_msc=int(now*1000),research_only=True)
                        research_profile={**research_profile,"spread_observations":profile_monitor.observe_spread(
                            (key,slot,symbol),tick,getattr(info,"point",None),int(now*1000))}
                        reader.verify_session()
                        market.write(slot,"research-profile",{**research_profile,"account_key":key,"symbol":symbol,
                            "stream_id":stream,"stream_epoch":epoch,"updated_at_msc":int(now*1000),"request_id":check})
                        research_at=now;research_request=check
                    from .broker_calendar.native import publish_template
                    calendar_key=(key,symbol,stream,epoch,generation,(research_profile or {}).get("fingerprint"))
                    if calendar_key!=calendar_identity or now-calendar_published_at>=2:
                        try:
                            publish_template(slot,account=key,server=profile["server"],symbol=symbol,
                                stream=stream,epoch=epoch,generation=generation,fingerprint=calendar_key[-1],
                                data_path=getattr(terminal,"data_path",""),login=profile["login"],
                                build=getattr(terminal,"build",None),time_proof=bot_time,now=int(now*1000))
                        except (OSError,ValueError,TypeError) as exc:diag.record(exc)
                        calendar_identity=calendar_key;calendar_published_at=now
                    from .instrument_profile import session_telemetry
                    telemetry=session_telemetry(profile_monitor,bot,(key,slot,symbol),tick,info,
                        int(time.time()*1000),profile=research_profile,stream=stream,epoch=epoch,
                        generation=generation,clock=bot_time,verified=bot_live)
                    research_risk=resolved_risk(research_limits(symbol),research_profile)
                    if research_risk:research_risk["spread_observations"]=telemetry["qualified"]
                    if research_profile and now-telemetry_at>=2:
                        market.write(slot,"research-profile",{**research_profile,"spread_telemetry":telemetry,
                            "spread_distribution":telemetry["qualified"],"account_key":key,"symbol":symbol,
                            "stream_id":stream,"stream_epoch":epoch,"updated_at_msc":int(now*1000),
                            "request_id":check})
                        telemetry_at=now
                    day=int(now//86400)
                    if day!=research_day:
                        research_day,research_equity=day,float(getattr(account,"equity",0) or 0)
                    equity=float(getattr(account,"equity",0) or 0)
                    research_peak=max(research_peak or equity,equity)
                    bot.step(slot=slot,account_key=key,symbol=symbol,stream=stream,epoch=epoch,
                        display_generation=generation,read=lambda frame,start,count: mapped_rates(
                            reader.read_bars(symbol,getattr(mt,"TIMEFRAME_"+frame),start,count),offset),
                        info=info,tick=tick,account=research_account(account),
                        ledger={"day_start_equity":research_equity,"peak":research_peak},
                        base={**research_limits(symbol),"params":params,"research_profile":research_profile,
                              "_shadow_history":lambda start,end: reader.shadow_ticks(symbol,start,end,
                                  bot_time.get("time_offset_ms") if bot_time.get("mapping_verified") else None),
                              "_calendar_time_proof":bot_time,"_calendar_server":profile["server"],
                              "research_risk":research_risk,"_time_offset_ms":bot_time.get("time_offset_ms")
                              if bot_time.get("mapping_verified") else None},live=bot_live,
                        mt=ReadOnlyEstimator(reader))
                except Exception as exc:
                    bot.interrupt(slot)
                    diag.record(exc)
                reactions.safe_update({"slot":slot,"symbol":symbol,"timeframe":tf,"generation":generation,
                    "stream_id":stream,"stream_epoch":epoch,"chart_revision":chart["chart_revision"],
                    "sequence":sequence,"price_basis":{0:"bid",1:"last"}.get(getattr(info,"chart_mode",None),"unknown"),
                    "forming_bar":forming,"tick":tick_data,"market_state":market_state,"max_tick_age_sec":10,
                    "basis_verified":verified,
                    "bar_open_time_msc":opening,"worker_published_at_ms":int(now*1000)})
                market.write(slot,"market",{"slot":slot,"symbol":symbol,"timeframe":tf,"generation":generation,
                    "stream_id":stream,"stream_epoch":epoch,"chart_revision":chart["chart_revision"],
                    "sequence":sequence,"new_tick":new_tick,"digits":int(info.digits),"point":market.finite(info.point),
                    "price_basis":{0:"bid",1:"last"}.get(getattr(info,"chart_mode",None),"unknown"),
                    "max_tick_age_sec":10,"forming_bar":forming,"tick":tick_data,"market_state":market_state,
                    "bar_open_time_msc":opening,"time_basis":"verified" if verified else "observed" if sane else None,
                    "time_verification":time_check,"bot_time_verification":bot_time,"account_verified":True,"terminal_verified":True,
                    "quote_available":bool(bid and ask),"tick_fresh":fresh,
                    "expected_bar_close_time_msc":market.close_time(tf,forming,chart["closed_bars"]) if fresh else None,
                    "worker_published_at_ms":int(now*1000)})
                if now-status_at>=2:
                    publish("CONNECTED_MARKET_DATA",extra={"symbol":symbol,"timeframe":tf,"generation":generation,
                        "time_verification":time_check,"terminal_verified":True,"quote_available":bool(bid and ask),
                        "bot_time_verification":bot_time,"bot_market_state":bot_market_state(bot_time,bool(bid and ask and 0<bid<=ask)),
                        "market_state":market_state,"tick_epoch":source/1000 if source else None,"tick_max_age_sec":10,
                        "tick_time":utc(source/1000) if source else None,"bid":bid,"ask":ask,
                        "spread_points":(ask-bid)/info.point if bid and ask and info.point else None,
                        "bar_open_time_msc":opening,"last_bar":utc(chart["closed_bars"][-1]["time"]/1000) if chart["closed_bars"] else None})
                failures=0
                wait(.5)
            except Exception as exc:
                bot.interrupt(slot)
                reactions.disconnect(int(time.time()*1000))
                connected=False
                reason=exc.code if isinstance(exc,ReadOnlySessionError) else "MARKET_DATA_UNAVAILABLE"
                connection={"ACCOUNT_MISMATCH":"ACCOUNT_MISMATCH","PORTABLE_MISMATCH":"PORTABLE_MISMATCH",
                            "LOGIN_REQUIRED":"AUTH_REQUIRED"}.get(reason,"MARKET_DATA_BLOCKED")
                detail=(diag.record(exc) if isinstance(exc,StageError) else diag.session(reason))
                if isinstance(exc,ReadOnlySessionError):
                    save_verification(reason,exc.checks)
                    detail={**detail,"checks":exc.checks}
                publish(connection,reason,{"diagnostic":detail})
                reader.close()
                selected=chart=forming_time=last_tick=None
                symbols={}
                catalog_at=0
                failures+=1
                # During a manual handoff, recheck promptly without ever logging in.
                wait(2 if request_id else (2,5,10,30)[min(failures-1,3)])
    finally:
        bot.close(slot)
        reactions.close()
        connected=False
        publish("DISCONNECTED","Market-data worker stopped")
        reader.close()


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--slot",required=True,choices=IDS)
    parser.add_argument("--config",required=True)
    parser.add_argument("--profile-store",required=True)
    parser.add_argument("--candidate-request")
    args=parser.parse_args()
    if os.name!="nt" or os.getenv("STUDIO_RUNTIME_MODE")!="WINDOWS_MT5_DEMO":
        raise SystemExit("Use the native Windows launcher")
    store=AccountStore(args.profile_store)
    if store.root.resolve()!=state.ROOT:raise SystemExit("State directory mismatch")
    profile,_=store.profile_for(args.slot,args.candidate_request)
    if account_mode(profile)!=AccountMode.REAL_READ_ONLY:raise SystemExit("Market worker requires REAL_READ_ONLY")
    import json
    base=json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
    with worker_lock(args.slot):
        run(args.slot,profile,store,args.candidate_request,params=base[args.slot].get("params",{}))


if __name__=="__main__":main()
