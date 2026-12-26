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
from .signal_insights import SignalStore, build, unavailable
from .strategies import validate_params
from .worker_common import bars_from_rates, stop_requested, utc, worker_lock


class ReadOnlySessionError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code=code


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
        if not terminal or not getattr(terminal,"connected",False):
            raise ReadOnlySessionError("BROKER_DISCONNECTED")
        if not account:raise ReadOnlySessionError("LOGIN_REQUIRED")
        data_path=getattr(terminal,"data_path",None)
        if not data_path or Path(data_path).resolve()!=self.path.parent:
            raise ReadOnlySessionError("PORTABLE_MISMATCH")
        if int(account.login)!=int(self.profile["login"]) or account.server!=self.profile["server"]:
            raise ReadOnlySessionError("ACCOUNT_MISMATCH")
        if account.trade_mode!=self._mt.ACCOUNT_TRADE_MODE_REAL:
            raise ReadOnlySessionError("EXPECTED_REAL_ACCOUNT")
        if getattr(account,"trade_allowed",None) is not False:
            raise ReadOnlySessionError("INVESTOR_READ_ONLY_REQUIRED")
        return True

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

    def close(self):
        self._mt.shutdown()


def run(slot,profile,store,request_id=None,mt=None,params=None):
    if account_mode(profile)!=AccountMode.REAL_READ_ONLY:
        raise RuntimeError("Market worker requires a REAL_READ_ONLY profile")
    if mt is None:
        import MetaTrader5 as mt
    path=terminal_path(store.read()["terminals"][profile["terminal_id"]]["path"])
    reader=RealMarketReader(mt,profile,path)
    key=profile_key(profile)
    diag=Diagnostics(slot)
    epoch=stream=None
    connected=False
    selected=chart=forming_time=last_tick=None
    catalog_at=status_at=history_retry=0
    symbols={}
    refresh_seen=None
    sequence=failures=0
    reconnect_seen=(market.read(slot,"reconnect",{}) or {}).get("id")
    params=validate_params(slot,params or {})
    state.command(slot,False)

    def publish(connection,reason=None,extra=None):
        nonlocal status_at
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
        if extra:snap.update(extra)
        state.write(slot,"status",snap)
        status_at=time.time()

    def wait(seconds):
        end=time.monotonic()+seconds
        while not stop_requested() and time.monotonic()<end:time.sleep(min(.25,max(0,end-time.monotonic())))

    try:
        while not stop_requested():
            token=(market.read(slot,"reconnect",{}) or {}).get("id")
            if token!=reconnect_seen:
                reconnect_seen=token
                connected=False
                publish("RECONNECTING")
                reader.close()
                selected=chart=forming_time=last_tick=None
                symbols={}
                catalog_at=history_retry=0
            try:
                if not connected:
                    reader.connect()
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
                try:tick=reader.read_tick(symbol)
                except StageError:tick=None
                try:forming_rows,bad=market.available_rates(reader.read_bars(symbol,getattr(mt,"TIMEFRAME_"+tf),0,1))
                except StageError:forming_rows,bad=[],1
                forming=forming_rows[0] if forming_rows and not bad else None
                opening=forming["time"] if forming else None
                if chart is None or opening!=forming_time or history_retry and now>=history_retry:
                    closed=[];events=[]
                    try:
                        raw=reader.read_bars(symbol,getattr(mt,"TIMEFRAME_"+tf),1,300)
                        closed,rejected=market.available_rates(raw)
                        if forming and closed and closed[-1]["time"]>=forming["time"]:
                            closed=[];rejected+=1
                        new_closed=bool(forming_time is not None and closed and closed[-1]["time"]==forming_time)
                        if rejected:raise RuntimeError("Invalid closed bars")
                        bars=bars_from_rates(raw,info)
                        if not closed or utc(closed[-1]["time"]/1000)!=bars[-1].time:
                            raise RuntimeError("Invalid closed bars")
                        result=analyze_with_insight(bars,slot,params)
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
                age=now-source/1000 if source else None
                sane=bool(age is not None and age>=0 and forming and forming["time"]<=source and bid and ask and 0<bid<=ask)
                fresh=bool(sane and age<=10)
                market_state="LIVE" if fresh else "STALE" if sane else "WAITING_FOR_TICK"
                tick_data={"bid":bid,"ask":ask,"last":market.finite(getattr(tick,"last",None)),
                           "source_time_msc":source,"received_at_msc":int(now*1000)}
                fingerprint=(source,bid,ask,tick_data["last"])
                new_tick=last_tick is not None and fingerprint!=last_tick
                last_tick=fingerprint
                sequence+=1
                reader.verify_session()
                market.write(slot,"market",{"slot":slot,"symbol":symbol,"timeframe":tf,"generation":generation,
                    "stream_id":stream,"stream_epoch":epoch,"chart_revision":chart["chart_revision"],
                    "sequence":sequence,"new_tick":new_tick,"digits":int(info.digits),"point":market.finite(info.point),
                    "price_basis":{0:"bid",1:"last"}.get(getattr(info,"chart_mode",None),"unknown"),
                    "max_tick_age_sec":10,"forming_bar":forming,"tick":tick_data,"market_state":market_state,
                    "bar_open_time_msc":opening,"time_basis":"observed" if sane else None,
                    "expected_bar_close_time_msc":market.close_time(tf,forming,chart["closed_bars"]) if fresh else None,
                    "worker_published_at_ms":int(now*1000)})
                if now-status_at>=2:
                    publish("CONNECTED_MARKET_DATA",extra={"symbol":symbol,"timeframe":tf,"generation":generation,
                        "market_state":market_state,"tick_epoch":source/1000 if source else None,"tick_max_age_sec":10,
                        "tick_time":utc(source/1000) if source else None,"bid":bid,"ask":ask,
                        "spread_points":(ask-bid)/info.point if bid and ask and info.point else None,
                        "bar_open_time_msc":opening,"last_bar":utc(chart["closed_bars"][-1]["time"]/1000) if chart["closed_bars"] else None})
                failures=0
                wait(.5)
            except Exception as exc:
                connected=False
                reason=exc.code if isinstance(exc,ReadOnlySessionError) else "MARKET_DATA_UNAVAILABLE"
                connection={"ACCOUNT_MISMATCH":"ACCOUNT_MISMATCH","PORTABLE_MISMATCH":"PORTABLE_MISMATCH",
                            "LOGIN_REQUIRED":"AUTH_REQUIRED"}.get(reason,"MARKET_DATA_BLOCKED")
                publish(connection,reason)
                reader.close()
                selected=chart=forming_time=last_tick=None
                symbols={}
                catalog_at=0
                diag.record(exc if isinstance(exc,StageError) else RuntimeError(reason))
                failures+=1
                wait((2,5,10,30)[min(failures-1,3)])
    finally:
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
