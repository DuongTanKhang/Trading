import json, math, tempfile, time, unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from app import demo_state as state, quad_market as market
from app.bot_store import BotStore, validate_config, DEFAULT
from app.position_sizing import D, effective_budget, size_for_budget, broker_size, profile_binding
from app.trade_plan import build_plan, grid
from app.entry_engine import scan, select, eligible_candidate
from app.mtf_market import KnownBar, MarketCache, eligible_closed_bars
from app.data import Candle
from app.strategy_zones import SignalZone
from app.trade_review import reconcile_deals, deal_net_pnl, review
from app.shadow_execution import ShadowBook
from app import learning_engine, strategy_versions

class BotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.root_patch=patch.object(state,"ROOT",self.root)
        self.root_patch.start()
        self.store=BotStore(self.root/"bots.sqlite")
        self.key=("a"*64,"smc","EURUSD.x")

    def tearDown(self):
        self.root_patch.stop()
        self.tmp.cleanup()

    def test_budget_and_grid_fail_closed(self):
        self.assertEqual(effective_budget(equity=1000,user_amount=10,user_mode="EQUITY_PERCENT",
            hard_loss_pct=.5,remaining_daily_budget=4,remaining_exposure_budget=8),D(4))
        args=dict(volume_min=".01",volume_max=".10",volume_step=".01",policy_volume_cap=".10",
                  margin_available=100,estimate_loss=lambda v:v*100,estimate_margin=lambda v:v*100)
        self.assertEqual(size_for_budget(budget=".01",**args).reason,"MIN_LOT_EXCEEDS_BUDGET")
        r=size_for_budget(budget="2.75",**args)
        self.assertEqual(r.volume,D(".02"))
        self.assertLessEqual(r.estimated_loss,r.effective_budget)
        for value in (None,True,"NaN","Infinity","-Infinity"):
            with self.assertRaises(ValueError):D(value)
        self.assertEqual(size_for_budget(budget=5,**{**args,"estimate_loss":lambda v:None}).reason,
                         "ESTIMATE_UNAVAILABLE")
        self.assertEqual(size_for_budget(budget=5,**{**args,"estimate_margin":lambda v:v*200},
                          ).reason,"READY")

    def test_risk_gate_and_version_scope(self):
        from app.position_sizing import risk_gate,RiskPurpose
        _,cfg,_,_,account,tick,info,ledger=self.execution_fixture()
        now=tick.time_msc/1000
        ledger={**ledger,"virtual":True}
        purpose=RiskPurpose.SHADOW_SIMULATION
        self.assertIsNone(risk_gate(cfg,tick,info,account,ledger,now,purpose=purpose))
        self.assertEqual(risk_gate(cfg,NS(bid=100,ask=101,time_msc=tick.time_msc),info,account,ledger,now,purpose=purpose),
                         "SPREAD_LIMIT")
        self.assertEqual(risk_gate(cfg,tick,info,account,{**ledger,"peak":20000},now,purpose=purpose),"DRAWDOWN_LIMIT")
        self.assertEqual(risk_gate(cfg,tick,info,account,{"virtual":True},now,purpose=purpose),"RISK_STATE_UNAVAILABLE")
        params={"lookback":5}
        self.assertNotEqual(strategy_versions.version_id("smc","base",params,"a","X"),
                            strategy_versions.version_id("smc","base",params,"b","X"))
        self.assertNotEqual(strategy_versions.version_id("smc","base",params,"a","X"),
                            strategy_versions.version_id("smc","base",params,"a","Y"))

    def test_broker_journal_evidence_and_idempotency(self):
        from app.demo_ledger import IntentLedger
        from app.broker_journal import reconcile
        from app.analysis_trace import stable_id
        ledger=IntentLedger(self.root/"intents.sqlite")
        scope,slot,symbol=self.key
        plan={"id":"plan","setup_id":"setup","candidate_id":"candidate","direction":"BUY",
              "trading_style":"SCALPING","style_version":"scalp-lab-1.0",
              "management_policy_version":"position-management-1.0",
              "strategy_version":"mtf-entry-1.0","entry_timeframe":"M1","expected_entry":100,
              "invalidation_level":99,"tick_size":.01,"entry_spread":.1,"size":{"estimated_loss":"10"}}
        uid=ledger.reserve(slot,scope,"bar",symbol,1,{"volume":.1},link=plan)
        ledger.transition(uid,"RESERVED","SENDING")
        ledger.transition(uid,"SENDING","FILLED",{"deal":1})
        tid=stable_id("demo-journey",scope,slot,uid)
        self.store.append(*self.key,"observation","obs",{"journey_id":tid,"time":1500,"bid":98,"ask":99.5})
        common={"position_id":42,"symbol":symbol,"magic":123,"volume":.1,"commission":-1,
                "swap":0,"fee":0}
        deals=[{**common,"ticket":1,"entry":0,"time_msc":1000,"price":100.1,"profit":0,
                "comment":"D"+uid[:22]},
               {**common,"ticket":2,"entry":1,"time_msc":2000,"price":98,"profit":-5,"reason":1}]
        args=dict(scope=scope,slot=slot,symbol=symbol,magic=123,deals=deals,positions=[],
                  mt=NS(DEAL_REASON_SL=1))
        reconcile(self.store,ledger,**args)
        reconcile(self.store,ledger,**args)
        rows=self.store.page(*self.key,"review")["rows"]
        self.assertEqual(len(rows),1)
        self.assertEqual(len(self.store.page(*self.key,"demo-lesson")["rows"]),1)
        self.assertEqual(rows[0]["exit_reason"],"STOP_LOSS")
        self.assertTrue({"ENTRY_PRICE_DRIFT","STRUCTURE_INVALIDATED","SPREAD_EXPANSION_OBSERVED",
                         "MISSING_TICK_PATH"}<={f["code"] for f in rows[0]["findings"]})

    def test_config_revision_and_real_guards(self):
        cfg=validate_config(DEFAULT)
        self.assertIsNone(cfg["risk_value"])
        self.assertEqual(self.store.save_config(*self.key,0,cfg),1)
        with self.assertRaisesRegex(ValueError,"CONFLICT"):self.store.save_config(*self.key,0,cfg)
        with self.assertRaisesRegex(ValueError,"REAL_READ_ONLY"):
            validate_config({**cfg,"policy":"DYNAMIC_RISK_V1","mode":"DEMO_AUTO","risk_value":1},real=True)
        with self.assertRaisesRegex(ValueError,"RISK_BUDGET_REQUIRED"):
            validate_config({**cfg,"policy":"DYNAMIC_RISK_V1","mode":"DEMO_AUTO"})
        self.assertEqual(validate_config({**cfg,"mode":"SHADOW"})["mode"],"SHADOW")
        with self.assertRaises(ValueError):validate_config({**cfg,"setup_timeframe":"D1"})
        with self.assertRaises(ValueError):validate_config({**cfg,"risk_value":"NaN"})
        self.store.control(*self.key,"nonce","ARM",1)
        self.store.save_config(*self.key,1,cfg)
        self.assertIsNone(self.store.command(*self.key))
        for changes in ({"mode":"INVALID"}, {"context_timeframes":[None]},
                        {"setup_timeframe":None}, {"entry_timeframes":None}):
            with self.assertRaises(ValueError):validate_config({**DEFAULT,**changes})

    def test_legacy_intent_migration_backs_up_and_is_idempotent(self):
        import sqlite3
        from contextlib import closing
        from app.demo_ledger import IntentLedger
        path=self.root/"legacy.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE intents(id TEXT PRIMARY KEY)")
            db.execute("INSERT INTO intents VALUES('old-intent')")
            db.commit()
        IntentLedger(path)
        backup=path.with_name(path.name+".pre-bot-v1.bak")
        self.assertTrue(backup.exists())
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute("SELECT id FROM intents").fetchone()[0],"old-intent")
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='intent_links'").fetchone())
        IntentLedger(path)
        self.assertEqual(len(list(self.root.glob("*.bak"))),1)

    def test_causal_cache_and_native_m3(self):
        now=int(time.time()*1000)
        def read(tf,start,count):
            sec=market.TIMEFRAMES[tf]
            opening=now//(sec*1000)*sec
            rows=[dict(time=opening-i*sec,open=100,high=101,low=99,close=100,
                       tick_volume=10,real_volume=0,spread=1) for i in range(301,-1,-1)]
            return rows[-count:] if start==0 else rows[-count-1:-1]
        cache=MarketCache()
        frames=cache.refresh(self.key,("M1","M3","M5","D1"),now,read,NS(point=.01))
        self.assertEqual(frames["M3"]["state"],"READY")
        self.assertEqual(frames["D1"]["state"],"UNVERIFIED_SESSION")
        bars=frames["M3"]["bars"]
        self.assertFalse(eligible_closed_bars(bars,now-1))
        self.assertTrue(eligible_closed_bars(bars,now))
        def gap(tf,start,count):
            rows=read(tf,start,count)
            if start:rows[-2]["time"]-=1
            return rows
        self.assertEqual(MarketCache().refresh(self.key,("M3",),now,gap,NS(point=.01))["M3"]["state"],"UNAVAILABLE")

    def candidate(self,slot="smc",version="mtf-entry-1.0"):
        now=1800000
        zone=SignalZone("z",slot,"FVG" if slot=="smc" else "zone","BUY",99,100,
            "2020-01-01T00:00:00Z",1,("ev",),"setup",5,95,101,"0.3","reaction-1",{},
            {"median_range":2,"range_low":99,"anchors":[{}]*6,"methods":["smc","wyckoff"]})
        bars=[]
        for i in range(14):
            start=(16+i)*60000
            c=Candle(str(i),100,101,99,100,100)
            if i==7:c=Candle(str(i),100,101,95,100,100)
            if i==13:c=Candle(str(i),100,105,99,104,100)
            bars.append(KnownBar("M1",start,start+60000,now,c))
        frames={tf:{"state":"READY","bars":tuple(bars)} for tf in ("M1","M3","M5")}
        reaction={"id":"reaction","status":"CONFIRMED","triggered_at_msc":1000000,"closed_signal_id":"sig"}
        cfg={**DEFAULT,"version":version,"_lookback":3}
        rows=scan(slot=slot,symbol=self.key[2],zone=zone,reaction=reaction,frames=frames,
                  config=cfg,now=now,bid=104,ask=104.01)
        return select(rows),zone,reaction,frames,cfg,rows

    def test_entry_rules_and_replay(self):
        for slot in ("wyckoff","smc","elliott","hybrid"):
            c,z,r,frames,cfg,rows=self.candidate(slot)
            self.assertIsNotNone(c,slot)
            self.assertTrue(eligible_candidate(c,1800000,True))
            self.assertFalse(eligible_candidate(c,1800000,False))
            learning_engine.capture(self.store,*self.key,c,z,r,frames,cfg,1800000,104,104.01)
            payload=self.store.get(*self.key,"replay",c.id)
            self.assertTrue(learning_engine.replay(payload,slot,self.key[2]),slot)
            self.assertFalse(learning_engine.replay({**payload,"now":1},slot,self.key[2]))
        c,z,r,frames,cfg,_=self.candidate()
        r["status"]="TESTING"
        self.assertIsNone(select(scan(slot="smc",symbol=self.key[2],zone=z,reaction=r,frames=frames,
            config=cfg,now=1800000,bid=104,ask=104.01)))

    def test_plan_tick_rounding_and_no_fake_stops(self):
        c,*_=self.candidate()
        info=NS(trade_tick_size=.05,point=.01,trade_stops_level=2)
        p=build_plan(c,scope=self.key[0],slot="smc",now=1800000,info=info,bid=104,ask=104.05,
                     target_r=2,setup_active=True)
        self.assertEqual(p.stop_loss,95)
        self.assertEqual(grid("95.023",".05",False),D("95.00"))
        with self.assertRaises(ValueError):
            build_plan(c,scope=self.key[0],slot="smc",now=1800000,info=info,bid=104,ask=104.03,
                       target_r=2,setup_active=True)

    def test_partial_deals_and_missing_cost(self):
        def deal(ticket,entry,volume,**extra):
            return dict(ticket=ticket,position_id=8,symbol="X",magic=1,entry=entry,volume=volume,
                        profit=1,commission=-.1,swap=0,fee=0,**extra)
        rows=[deal(1,0,1),deal(2,1,.4)]
        self.assertEqual(reconcile_deals(rows,position_id=8,symbol="X",magic=1)["state"],"PARTIALLY_CLOSED")
        rows.append(deal(3,1,.6))
        self.assertEqual(reconcile_deals(rows,position_id=8,symbol="X",magic=1)["state"],"CLOSED")
        rows[-1]["fee"]=None
        self.assertIsNone(deal_net_pnl(rows))
        self.assertFalse(review({"id":"t","net_pnl":None,"data_quality":"MISSING_COSTS","bot_owned":True})["learning_eligible"])
        rows[0]["magic"]=2
        self.assertEqual(reconcile_deals(rows,position_id=8,symbol="X",magic=1)["state"],"EXTERNAL_OR_REVERSAL")

    def test_shadow_never_uses_trade_api_and_restart_preserves_position(self):
        c,*_=self.candidate()
        info=NS(trade_tick_size=.01,point=.01,trade_stops_level=1)
        plan=build_plan(c,scope=self.key[0],slot="smc",now=1800000,info=info,bid=104,ask=104.01,
                        target_r=2,setup_active=True)
        book=ShadowBook(self.store,*self.key)
        book.virtual_ledger="virtual-test"
        size=NS(volume=D(".01"),estimated_loss=D(5),estimated_margin=D(1),effective_budget=D(5),reason="READY")
        book.start(plan,size,1800000,"cohort",.01)
        from dataclasses import replace
        book.start(replace(plan,id="other-plan",setup_id="other-setup"),size,1800000,"cohort",.01,1)
        self.assertEqual(self.store.page(*self.key,"skipped")["rows"][0]["reason"],"DAILY_ENTRY_CAP")
        book.observe(106,106.01,1800001,lambda t,p:D("1.25"))
        self.assertEqual(len(book.open),1)
        restarted=ShadowBook(self.store,*self.key)
        restarted.virtual_ledger="virtual-test"
        restarted.recover()
        rows=self.store.page(*self.key,"closed")["rows"]
        self.assertEqual(rows,[])
        self.assertEqual(next(iter(restarted.open.values()))["position_state"],"SUSPENDED_NO_FEED")
        restarted.observe(106,106.01,1800002,lambda t,p:D("1.25"))
        self.assertEqual(next(iter(restarted.open.values()))["position_state"],"UNRESOLVED_PATH")

    def test_learning_requires_evidence_and_holdout_cannot_be_reused(self):
        with self.assertRaisesRegex(ValueError,"INSUFFICIENT"):strategy_versions.propose(self.store,*self.key)
        self.assertTrue(learning_engine.claim_holdout(self.store,*self.key,100,200,"one"))
        self.assertFalse(learning_engine.claim_holdout(self.store,*self.key,150,250,"two"))
        self.assertTrue(learning_engine.claim_holdout(self.store,*self.key,150,250,"one"))
        self.assertFalse(strategy_versions.approved(self.store,*self.key,"mtf-entry-1.0"))
        self.assertEqual(learning_engine.metrics([])["count"],0)

    def test_paired_learning_folds_and_locked_holdout(self):
        version=strategy_versions.version_id("smc",strategy_versions.BASE,{"lookback":5})
        self.store.append(*self.key,"version",version,{"slot":"smc","params":{"lookback":5}})
        proposal={"id":"proposal","baseline":strategy_versions.BASE,"candidate":version}
        for i in range(150):
            for v,pnl in ((strategy_versions.BASE,"1"),(version,"2")):
                tid=f"{v}-{i}"
                self.store.append(*self.key,"closed",tid,{"id":tid,"setup_id":str(i),"cohort":"same",
                    "mode":"SHADOW","version":v,"data_quality":"COMPLETE","bot_owned":True,"gap":False,
                    "net_pnl":pnl,"initial_risk":"1","opened":1000+i*100,"closed_at":1050+i*100,
                    "candidate_id":tid})
        with patch.object(learning_engine,"replay",return_value=True),patch.object(self.store,"get",wraps=self.store.get) as get:
            # Replay inputs are supplied by the fixture; no market data is invented by the evaluator.
            original=get._mock_wraps
            get.side_effect=lambda *a: {} if a[3]=="replay" else original(*a)
            # A nonempty replay record is required.
            get.side_effect=lambda *a: {"fixture":True} if a[3]=="replay" else original(*a)
            report=learning_engine.evaluate(self.store,*self.key,proposal)
        self.assertEqual(report["status"],"READY_FOR_REVIEW")
        self.assertEqual([f["baseline"]["count"] for f in report["folds"]],[60,30,30,30])

    def test_api_local_scope_revision_and_real_guard(self):
        from fastapi.testclient import TestClient
        from app import main,bot_api
        view={"connected":True,"demo_verified":True,"tick_fresh":True,"market_state":"LIVE",
              "positions_data":[],"orders_data":[],"reconciliation_required":False}
        snap={"session_nonce":"nonce","config_revision":0,"instrument_binding":"a"*24}
        headers={"origin":"http://localhost:3000","X-Studio-Control":"local-demo"}
        with patch.object(bot_api,"scope",return_value=(self.key,view,False,self.store)), \
             patch.object(bot_api,"snapshot",return_value=snap), \
             patch.object(main,"demo_control_enabled",return_value=True),TestClient(main.app) as client:
            url="/api/demo/smc/bot/config"
            body={"expected_revision":0,"config":DEFAULT}
            self.assertEqual(client.post(url,json=body).status_code,403)
            self.assertEqual(client.post(url,json=body,headers=headers).status_code,200)
            self.assertEqual(client.post(url,json=body,headers=headers).status_code,409)
            self.assertEqual(client.post("/api/demo/smc/bot/control",headers=headers,
                json={"action":"START","nonce":"nonce","revision":1}).status_code,409)
        with patch.object(bot_api,"scope",return_value=(self.key,view,True,self.store)),TestClient(main.app) as client:
            self.assertEqual(client.post("/api/demo/smc/bot/control",headers=headers,
                json={"action":"ARM","nonce":"nonce","revision":1,"confirmation":"ARM DEMO"}).status_code,403)

    def test_four_independent_research_runtimes_never_send(self):
        from app.autonomous_bot import BotRuntime
        now=int(time.time()*1000)
        info=NS(point=.01,trade_tick_size=.01,chart_mode=0)
        tick=NS(bid=100,ask=100.01,last=100,time_msc=now)
        mt=NS(order_send=Mock(side_effect=AssertionError("Research must not send")),
              order_check=Mock(side_effect=AssertionError("Shadow must not check orders")))
        def read(tf,start,count):
            sec=market.TIMEFRAMES[tf]
            opening=now//(sec*1000)*sec
            rows=[]
            for i in range(301,-1,-1):
                v=100+math.sin(i/7)*2
                rows.append(dict(time=opening-i*sec,open=v,high=v+.5,low=v-.5,close=v,
                                 tick_volume=100,real_volume=0,spread=1))
            return rows[-count:] if start==0 else rows[-count-1:-1]
        runtimes=[]
        try:
            for slot in ("wyckoff","smc","elliott","hybrid"):
                bot=BotRuntime(store=self.store);runtimes.append(bot)
                # The synthetic rates use a fixed timestamp across all four runtimes.
                with patch("app.autonomous_bot.time", NS(time=lambda: now/1000)):
                    bot.step(slot=slot,account_key=self.key[0],symbol=self.key[2],stream="s-"+slot,epoch=1,
                        display_generation=0,read=read,info=info,tick=tick,account=None,ledger={},base={},
                        live=True,mt=mt,execute=Mock(side_effect=AssertionError("No execution")))
                snap=market.read(slot,"bot")
                self.assertEqual(snap["slot"],slot)
                self.assertEqual(snap["mode"],"OBSERVE")
                self.assertFalse(snap["running"])
                self.assertEqual(snap["frames"]["M3"],"READY")
            mt.order_send.assert_not_called();mt.order_check.assert_not_called()
        finally:
            for bot in runtimes:bot.close("smc")

    def test_sse_scopes_bot_events_and_redacts_account_key(self):
        import asyncio
        from app import main, signal_api, reaction_api
        slots=("wyckoff","smc","elliott","hybrid")
        views={}
        for slot in slots:
            view={"connected":True,"symbol":"TEST-"+slot,"stream_id":"s-"+slot,
                  "stream_epoch":1,"generation":2,"timeframe":"M1"}
            views[slot]=view
            market.write(slot,"bot",{**view,"account_key":"private","updated_at_msc":int(time.time()*1000),
                "scanner":[{"timeframe":"M1"}],"risk":{"reason":"READY"}})
        async def collect():
            async def disconnected():return False
            response=await main.demo_stream(NS(is_disconnected=disconnected))
            messages=[]
            try:
                async for chunk in response.body_iterator:
                    messages.append(json.loads(chunk.removeprefix("data: ").strip()))
                    if len([m for m in messages if m["type"]=="risk_preview"])==4:break
            finally:await response.body_iterator.aclose()
            return messages
        with patch.object(main,"managed_status",side_effect=lambda s,**kw:views[s]), \
             patch.object(signal_api,"scope",side_effect=lambda s:("private",views[s])), \
             patch.object(main,"demo_control_enabled",return_value=False), \
             patch.object(main,"aligned",return_value=False), \
             patch.object(reaction_api,"current",return_value=None):
            messages=asyncio.run(collect())
        for kind in ("bot_status","entry_update","risk_preview"):
            self.assertEqual({m["slot"] for m in messages if m["type"]==kind},set(slots))
        self.assertNotIn("private",json.dumps(messages))

    def test_runtime_shadow_candidate_pipeline(self):
        from app import autonomous_bot as runtime
        from app import auto_mtf
        from dataclasses import replace
        _,zone,reaction,frames,_,_=self.candidate()
        now=int(time.time()*1000)
        delta=now//60000*60000-1800000
        frames={tf:{**f,"opening":now//3600000*3600000,
                    "bars":tuple(replace(b,opened_at_msc=b.opened_at_msc+delta,
                        closed_at_msc=b.closed_at_msc+delta,available_at_msc=now-1) for b in f["bars"])}
                for tf,f in frames.items()}
        frames["H1"]=frames["M1"]
        frames["H1"]["forming"]={}
        reaction_at=reaction["triggered_at_msc"]+delta
        rt=NS(zone=zone,status="CONFIRMED",triggered_at_msc=reaction_at,closed_signal_id="sig")
        engine=NS(planner=NS(params={"period":24,"confirm":6,"hold":12}),
            zones={zone.id:rt},events=[{"zone_id":zone.id,"phase":"TRIGGERED","id":"reaction"}],
            refresh_zones=Mock(),observe=Mock(),suspend=Mock())
        mt,cfg,_,_,account,_,info,ledger=self.execution_fixture()
        info.chart_mode=0
        mt.order_calc_profit=lambda typ,s,v,e,x:(x-e)*v*10
        base={**cfg,"params":{}}
        binding=profile_binding(base,self.key[2],self.key[0],info)
        base["risk_profiles"]={self.key[2]:cfg["risk_profiles"]["X"]}
        binding=profile_binding(base,self.key[2],self.key[0],info)
        config=validate_config({**DEFAULT,"mode":"SHADOW","policy":"DYNAMIC_RISK_V1","version":"mtf-entry-1.0",
            "context_timeframes":["H1"],
            "risk_value":20,"cost_model":cfg["cost_model"],"profile_binding":binding})
        self.store.save_config(*self.key,0,config)
        bot=runtime.BotRuntime(store=self.store)
        try:
            with patch.object(auto_mtf,"ReactionEngine",return_value=engine), \
                 patch.object(auto_mtf,"analyze_with_insight",return_value=NS(states=[1],events=[])), \
                 patch.object(runtime.MarketCache,"refresh",return_value=frames):
                bot.step(slot=self.key[1],account_key=self.key[0],symbol=self.key[2],stream="s",epoch=1,
                    display_generation=0,read=Mock(),info=info,
                    tick=NS(bid=104,ask=104.01,last=104,time_msc=now),account=account,ledger=ledger,
                    base=base,live=True,mt=mt,execute=Mock(side_effect=AssertionError("No execution")))
            snap=market.read("smc","bot")
            self.assertIsNotNone(snap.get("risk"),str(snap))
            self.assertEqual(snap["risk"]["reason"],"READY")
            self.assertEqual(snap["state"],"SHADOW_OPENED")
            self.assertEqual(len(self.store.page(*self.key,"journey")["rows"]),1)
            mt.order_check.assert_not_called();mt.order_send.assert_not_called()
            from app.real_research import ReadOnlyEstimator, research_limits, research_account
            account.currency="USD"
            real_store=BotStore(self.root/"real.sqlite")
            limits={**research_limits(self.key[2]),"risk_profiles":{self.key[2]:cfg["risk_profiles"]["X"]}}
            real_binding=profile_binding(limits,self.key[2],self.key[0],info)
            real_store.save_config(*self.key,0,{**config,"profile_binding":real_binding,"virtual_equity":1000})
            estimator=ReadOnlyEstimator(NS(_mt=mt,calculate_profit=mt.order_calc_profit,
                                           calculate_margin=mt.order_calc_margin))
            self.assertFalse(hasattr(estimator,"order_send"))
            self.assertFalse(hasattr(estimator,"order_check"))
            real_bot=runtime.BotRuntime(real=True,store=real_store)
            try:
                with patch.object(auto_mtf,"ReactionEngine",return_value=engine), \
                     patch.object(auto_mtf,"analyze_with_insight",return_value=NS(states=[1],events=[])), \
                     patch.object(runtime.MarketCache,"refresh",return_value=frames):
                    real_bot.step(slot=self.key[1],account_key=self.key[0],symbol=self.key[2],stream="real-s",
                        epoch=1,display_generation=0,read=Mock(),info=info,
                        tick=NS(bid=104,ask=104.01,last=104,time_msc=now),
                        account=research_account(account),ledger=ledger,base=limits,live=True,mt=estimator,
                        execute=Mock(side_effect=AssertionError("Real research must not execute")))
                self.assertEqual(market.read("smc","bot")["risk"]["reason"],"READY")
                self.assertEqual(len(real_store.page(*self.key,"journey")["rows"]),1)
                mt.order_check.assert_not_called();mt.order_send.assert_not_called()
            finally:real_bot.close("smc")
        finally:bot.close("smc")

    def test_v2_shadow_structural_plan_without_execution(self):
        from app.autonomous_bot import BotRuntime
        from dataclasses import replace
        _,zone,reaction,frames,_,_=self.candidate()
        now=int(time.time()*1000)
        delta=now//60000*60000-1800000
        frames={tf:{**f,"opening":now//3600000*3600000,
                    "bars":tuple(replace(b,opened_at_msc=b.opened_at_msc+delta,
                        closed_at_msc=b.closed_at_msc+delta,available_at_msc=now-1) for b in f["bars"])}
                for tf,f in frames.items()}
        for tf in ("H4","H1","M30","M15"):frames[tf]={**frames["M1"]}
        zone=replace(zone,context={**zone.context,"structure":[{"kind":"EQH","price":110}]})
        rt=NS(zone=zone,status="CONFIRMED",triggered_at_msc=reaction["triggered_at_msc"]+delta,
              closed_signal_id="sig")
        engine=NS(planner=NS(params={}),suspend=Mock(),
                  events=[{"zone_id":zone.id,"phase":"TRIGGERED","id":"reaction"}])
        mt,cfg,_,_,account,_,info,ledger=self.execution_fixture()
        info.chart_mode=0
        mt.order_calc_profit=lambda typ,s,v,e,x:(x-e)*v*10
        base={**cfg,"risk_profiles":{self.key[2]:cfg["risk_profiles"]["X"]}}
        binding=profile_binding(base,self.key[2],self.key[0],info)
        self.store.save_config(*self.key,0,validate_config({**DEFAULT,"mode":"SHADOW","risk_value":20,
            "profile_binding":binding,"cost_model":cfg["cost_model"]}))
        bot=BotRuntime(store=self.store)
        def update(**kwargs):
            bot.registry.engines={"H1":engine}
            return ({"H4":{"state":"READY","direction":1}},[1],{"H1":{"state":"WATCHING"}},[("H1",engine,rt)])
        try:
            with patch.object(bot.registry,"update",side_effect=update), \
                 patch("app.autonomous_bot.MarketCache.refresh",return_value=frames), \
                 patch("app.learning_scheduler.schedule"):
                bot.step(slot=self.key[1],account_key=self.key[0],symbol=self.key[2],stream="s",epoch=1,
                    display_generation=0,read=Mock(),info=info,
                    tick=NS(bid=104,ask=104.01,last=104,time_msc=now),account=account,ledger=ledger,
                    base=base,live=True,mt=mt,execute=Mock(side_effect=AssertionError("No execution")))
            snap=market.read("smc","bot")
            self.assertEqual(snap["plan"]["exit_source"],"LIQUIDITY_LEVEL",snap)
            self.assertEqual(snap["risk"]["reason"],"READY")
            self.assertEqual(snap["selection_policy"],"causal-method-policy-2.0")
            mt.order_check.assert_not_called();mt.order_send.assert_not_called()
        finally:bot.close("smc")

    def test_styled_shadow_runtime_with_disabled_terminal_permissions(self):
        from app.autonomous_bot import BotRuntime
        from app.trading_styles import style_config
        from app.session_calendar import BrokerCalendar,Session
        from dataclasses import replace
        _,zone,reaction,frames,_,_=self.candidate()
        now=int(time.time()*1000)
        delta=now//60000*60000-1800000
        frames={tf:{**f,"opening":now//3600000*3600000,
            "bars":tuple(replace(b,opened_at_msc=b.opened_at_msc+delta,
                closed_at_msc=b.closed_at_msc+delta,available_at_msc=now-1) for b in f["bars"])}
            for tf,f in frames.items()}
        for tf in ("H4","H1","M30","M15"):frames[tf]={**frames["M1"]}
        scalp_bars=list(frames["M5"]["bars"])
        scalp_bars[-2]=replace(scalp_bars[-2],candle=replace(scalp_bars[-2].candle,low=94))
        frames["M5"]={**frames["M5"],"bars":tuple(scalp_bars)}
        zone=replace(zone,context={**zone.context,"structure":[
            {"kind":"BOS","confirmed_at":"2026-12-28T00:00:00Z"},{"kind":"EQH","price":110}]})
        rt=NS(zone=zone,status="CONFIRMED",triggered_at_msc=frames["M1"]["bars"][-1].closed_at_msc-1000,
              closed_signal_id="sig")
        engine=NS(planner=NS(params={}),suspend=Mock(),
                  events=[{"zone_id":zone.id,"phase":"TRIGGERED","id":"reaction"}])
        mt,cfg,_,_,account,_,info,ledger=self.execution_fixture()
        account.trade_allowed=account.trade_expert=False
        info.chart_mode=0
        mt.order_calc_profit=lambda typ,s,v,e,x:(x-e)*v*10
        base={**cfg,"risk_profiles":{self.key[2]:cfg["risk_profiles"]["X"]},
            "_replay_spread_binding":{"spread_scope":"test","fingerprint":"test"},
            "spread_observations":{"scope":"test","fingerprint":"test","source":"OBSERVED_BID_ASK",
                "count":20,"coverage_ms":6000,"p95_bps":2,"session_start_msc":now-60000,
                "session_end_msc":now+60000,"observed_at_msc":now-1,"last_tick_msc":now-2}}
        binding=profile_binding(base,self.key[2],self.key[0],info)
        settings=validate_config({**DEFAULT,**style_config("SCALPING"),"mode":"SHADOW",
            "risk_value":20,"cost_model":cfg["cost_model"],"profile_binding":binding})
        self.store.save_config(*self.key,0,settings)
        cal=BrokerCalendar("TEST",0,0,now+86400000,(Session("test",0,now+86400000),),{})
        bot=BotRuntime(store=self.store)
        def update(**kwargs):
            bot.registry.engines={"H1":engine}
            return ({"M15":{"state":"READY","direction":1}},[1],{},[("M5",engine,rt)])
        execute=Mock(side_effect=AssertionError("Shadow cannot execute"))
        try:
            with patch.object(bot.registry,"update",side_effect=update), \
                 patch("app.autonomous_bot.MarketCache.refresh",return_value=frames), \
                 patch("app.session_calendar.calendar_status",return_value=(cal,"VERIFIED_DATED")):
                bot.step(slot=self.key[1],account_key=self.key[0],symbol=self.key[2],stream="s",epoch=1,
                    display_generation=0,read=Mock(),info=info,
                    tick=NS(bid=104,ask=104.01,last=104,time_msc=now),account=account,ledger=ledger,
                    base=base,live=True,mt=mt,execute=execute)
            snap=market.read("smc","bot")
            self.assertEqual(snap["state"],"SHADOW_OPENED",snap)
            self.assertEqual(len(self.store.page(*self.key,"journey")["rows"]),1)
            self.assertNotIn("NOT_ARMED",{x["code"] for x in snap["active_blockers"]})
            execute.assert_not_called();mt.order_check.assert_not_called();mt.order_send.assert_not_called()
        finally:bot.close("smc")

    def test_compare_shadow_cycle_metrics_synthetic(self):
        from app.autonomous_bot import BotRuntime
        from app.auto_mtf import SetupRegistry
        from app.trading_styles import style_config
        from app.session_calendar import BrokerCalendar,Session
        from app.shadow_metrics import summary
        _,_,_,frames,_,_=self.candidate()
        now=int(time.time()*1000)
        mt,cfg,_,_,account,_,info,ledger=self.execution_fixture()
        account.trade_allowed=account.trade_expert=False
        info.chart_mode=0
        base={**cfg,"risk_profiles":{self.key[2]:cfg["risk_profiles"]["X"]}}
        settings=validate_config({**DEFAULT,**style_config("INTRADAY"),"mode":"SHADOW",
            "compare_styles":True,"risk_value":20,"cost_model":cfg["cost_model"],
            "profile_binding":profile_binding(base,self.key[2],self.key[0],info)})
        self.store.save_config(*self.key,0,settings)
        cal=BrokerCalendar("TEST",0,0,now+86400000,(Session("test",0,now+86400000),),{})
        def update(registry,**kwargs):
            registry.engines={"H1":NS(planner=NS(params={}),suspend=Mock(),events=[])}
            return ({},[],{},[])
        bot=BotRuntime(store=self.store)
        try:
            with patch.object(SetupRegistry,"update",autospec=True,side_effect=update), \
                 patch("app.autonomous_bot.MarketCache.refresh",return_value=frames), \
                 patch("app.session_calendar.calendar_status",return_value=(cal,"VERIFIED_DATED")):
                for _ in range(20):
                    bot.step(slot=self.key[1],account_key=self.key[0],symbol=self.key[2],stream="s",epoch=1,
                        display_generation=0,read=Mock(),info=info,
                        tick=NS(bid=100,ask=100.01,last=100,time_msc=now),account=account,
                        ledger=ledger,base=base,live=True,mt=mt,execute=None)
            metrics=summary(bot)
            assert metrics["samples"]==20 and metrics["includes_comparisons"]
            assert len(bot.comparisons)==3
            print("SYNTHETIC_COMPARE_METRICS",json.dumps(metrics,sort_keys=True))
            mt.order_check.assert_not_called();mt.order_send.assert_not_called()
        finally:bot.close(self.key[1])

    def test_research_shadow_real_scanner_to_close(self):
        self.research_shadow_real_scanner_to_close("BUY")

    def test_research_shadow_real_scanner_sell_to_close(self):
        self.research_shadow_real_scanner_to_close("SELL")

    def research_shadow_real_scanner_to_close(self,direction):
        from dataclasses import replace
        from app.autonomous_bot import BotRuntime
        from app.trading_styles import style_config
        from app.session_calendar import BrokerCalendar,Session
        from app.method_runtime import research_choices
        from test_method_entry_v36 import bars,mirror

        now=int(time.time()*1000)
        def timed(rows,tf,interval,end):
            if direction=="SELL":rows=mirror(rows)
            raw=bars(rows,tf)
            return tuple(replace(b,opened_at_msc=end-(len(raw)-i)*interval,
                closed_at_msc=end-(len(raw)-i-1)*interval,
                available_at_msc=end-(len(raw)-i-1)*interval) for i,b in enumerate(raw))
        rows=[(100,101,99,100)]*20+[(100,103,100,102),(102,102.2,100.9,101.5),
            (101.5,102,100.5,101.5),(102,106,101,103),(103,104,101,102),(102,103,101,102)]
        setup=timed(rows,"M15",900000,now-180000)
        entry=timed([(100,101,99.5,100)]*5+[(100,104,99.5,103)],"M1",60000,now-1000)
        frames={tf:{"state":"READY","bars":tuple(replace(b,timeframe=tf) for b in entry)}
                for tf in ("H4","H1","M30","M15","M5","M3","M1")}
        frames["M15"]={"state":"READY","bars":setup}
        variant="WYCKOFF_RANGE_CONTINUATION"
        key=(self.key[0],"wyckoff",self.key[2])
        # The setup must have been observed before the entry close.
        research_choices(store=self.store,key=key,variant=variant,style="INTRADAY",style_version="test",
            setup_tfs=("M15",),entry_tfs=(),frames=frames,matrix={},now=now-120000,
            bid=101.49,ask=101.5,point=.01,cache={},record=lambda *a,**k:None)
        mt,cfg,_,_,account,_,info,ledger=self.execution_fixture()
        account.trade_allowed=account.trade_expert=False
        info.chart_mode=0
        mt.order_calc_profit=lambda typ,s,v,e,x:(x-e)*v*10*(1 if typ==0 else -1)
        base={**cfg,"risk_profiles":{key[2]:cfg["risk_profiles"]["X"]}}
        binding=profile_binding(base,key[2],key[0],info)
        settings=validate_config({**DEFAULT,**style_config("INTRADAY"),"mode":"SHADOW",
            "research_entry_variant":variant,"risk_value":20,"cost_model":cfg["cost_model"],
            "profile_binding":binding})
        self.store.save_config(*key,0,settings)
        cal=BrokerCalendar("TEST",0,0,now+86400000,(Session("test",0,now+86400000),),{})
        bot=BotRuntime(store=self.store)
        engine=NS(planner=NS(params={}),suspend=Mock(),events=[])
        def update(**kwargs):
            bot.registry.engines={"H1":engine}
            return ({},[],{},[])
        execute=Mock(side_effect=AssertionError("Shadow cannot execute"))
        try:
            with patch.object(bot.registry,"update",side_effect=update), \
                 patch("app.autonomous_bot.MarketCache.refresh",return_value=frames), \
                 patch("app.session_calendar.calendar_status",return_value=(cal,"VERIFIED_DATED")):
                bot.step(slot=key[1],account_key=key[0],symbol=key[2],stream="s",epoch=1,
                    display_generation=0,read=Mock(),info=info,
                    tick=NS(bid=101.49 if direction=="BUY" else 98.5,
                            ask=101.5 if direction=="BUY" else 98.51,
                            last=101.49 if direction=="BUY" else 98.5,time_msc=now),account=account,
                    ledger=ledger,base=base,live=True,mt=mt,execute=execute)
            snap=market.read(key[1],"bot")
            self.assertEqual(snap["state"],"SHADOW_OPENED",snap)
            journey=self.store.page(*key,"journey")["rows"]
            self.assertEqual(len(journey),1)
            self.assertEqual(journey[0]["entry_evidence"]["variant"],variant)
            bid,ask=(106,106.01) if direction=="BUY" else (93.99,94)
            bot.book.observe(bid,ask,now+1000,lambda t,p: 2)
            self.assertEqual(len(self.store.page(*key,"closed")["rows"]),1)
            execute.assert_not_called();mt.order_check.assert_not_called();mt.order_send.assert_not_called()
        finally:bot.close(key[1])

    def execution_fixture(self):
        from app.trade_plan import TradePlan
        from app.demo_ledger import IntentLedger
        info=NS(point=.01,trade_tick_size=.01,volume_min=.01,volume_max=.1,volume_step=.01,
            volume_limit=0,trade_stops_level=1,trade_freeze_level=0,trade_mode=4,filling_mode=2)
        account=NS(trade_mode=0,login=1,server="demo",equity=10000,margin_free=1000,
                   trade_allowed=True,trade_expert=True)
        tick=NS(bid=100.01,ask=100.02,time_msc=int(time.time()*1000))
        scope=IntentLedger.account_key("demo",1)
        prof={"verified":True,"volume":.1,"max_spread_points":20,"max_tick_age_sec":30,
              "stop_points":20,"take_points":40,"fill_mode":"IOC","max_loss_pct":.5}
        cfg={**prof,"symbol":"X","server":"demo","login":1,"magic":123,"max_drawdown_pct":5,
             "max_daily_loss_pct":2,"max_daily_entries":5,"min_free_margin":100,
             "risk_mode":"MONEY","risk_value":20,"risk_profiles":{"X":prof},
             "cost_model":{"verified":True,"commission_per_lot":0,"fee_per_lot":0,
                           "swap_reserve_per_lot":0,"slippage_ticks":0}}
        cfg["profile_binding"]=profile_binding(cfg,"X",scope,info)
        now=int(time.time()*1000)
        plan=TradePlan("plan","candidate","setup",scope,"smc","X","BUY","H1","M1","version",
                       "dynamic-risk-1",now,now+60000,100.02,99,102,99,"ask",("e",))
        mt=NS(ACCOUNT_TRADE_MODE_DEMO=0,ORDER_TYPE_BUY=0,ORDER_TYPE_SELL=1,
              TRADE_ACTION_DEAL=1,ORDER_TIME_GTC=0,ORDER_FILLING_IOC=1,TRADE_RETCODE_DONE=10009,
              account_info=lambda:account,symbol_info=lambda s:info,symbol_info_tick=lambda s:tick,
              positions_get=lambda:[],orders_get=lambda:[],
              order_calc_profit=lambda typ,s,v,e,x:(x-e)*v*1000,
              order_calc_margin=lambda *args:10,order_check=Mock(return_value=NS(retcode=0)),
              order_send=Mock(return_value=NS(retcode=10009,deal=1,order=2,price=100.02)))
        ledger={"peak":10000,"day_start_equity":10000}
        size=broker_size(mt,plan,cfg,info,account,ledger)
        self.assertEqual(size.reason,"READY")
        return mt,cfg,plan,size,account,tick,info,ledger

    def test_only_existing_executor_sends_once_and_rechecks(self):
        from app import demo_worker
        mt,cfg,plan,size,account,tick,info,ledger=self.execution_fixture()
        state.command("smc",True)
        args=(mt,"smc",cfg,[NS(time="bar")],1,account,tick,info,ledger)
        with self.assertRaises(RuntimeError):
            demo_worker.attempt_open(*args,plan=plan,size=size,valid=lambda:False)
        mt.order_send.assert_not_called()
        result=demo_worker.attempt_open(*args,plan=plan,size=size,valid=lambda:True)
        self.assertEqual(result,"FILLED")
        self.assertEqual(demo_worker.attempt_open(*args,plan=plan,size=size,valid=lambda:True),"SKIPPED_DUPLICATE")
        mt.order_send.assert_called_once()
        self.assertEqual(mt.order_check.call_count,1)

    def test_native_gate_and_broker_closed_never_send(self):
        from app import demo_worker
        from app.mt5_native_session import native_entry_gate,NATIVE
        mt,cfg,plan,size,account,tick,info,ledger=self.execution_fixture()
        mt.TRADE_RETCODE_MARKET_CLOSED=10018
        state.command("smc",True)
        args=(mt,"smc",cfg,[NS(time="bar")],1,account,tick,info,ledger)
        blocked=lambda:native_entry_gate(None,int(time.time()*1000),demo=True,policy=NATIVE,
            started=True,style="SCALPING",permission=None,max_hold=1800)[0]
        with self.assertRaises(RuntimeError):
            demo_worker.attempt_open(*args,plan=plan,size=size,valid=blocked)
        mt.order_check.assert_not_called()
        mt.order_send.assert_not_called()
        mt.order_check.return_value=NS(retcode=10018)
        self.assertEqual(demo_worker.attempt_open(*args,plan=plan,size=size,valid=lambda:True),
                         "BROKER_MARKET_CLOSED")
        mt.order_send.assert_not_called()

    def test_changed_quote_and_real_account_never_send(self):
        from app import demo_worker
        mt,cfg,plan,size,account,tick,info,ledger=self.execution_fixture()
        state.command("smc",True)
        mt.symbol_info_tick=Mock(side_effect=[tick,NS(bid=100.02,ask=100.03,time_msc=tick.time_msc)])
        with self.assertRaises(RuntimeError):
            demo_worker.attempt_open(mt,"smc",cfg,[NS(time="bar")],1,account,tick,info,ledger,
                                     plan=plan,size=size,valid=lambda:True)
        mt.order_send.assert_not_called()
        account.trade_mode=2
        with self.assertRaises(RuntimeError):
            demo_worker.attempt_open(mt,"smc",cfg,[NS(time="bar2")],1,account,tick,info,ledger,
                                     plan=plan,size=size,valid=lambda:True)
        mt.order_send.assert_not_called()

if __name__=="__main__":unittest.main()
