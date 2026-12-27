import unittest
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient

from app.bot_store import DEFAULT, validate_config
from app import strategy_versions
from app.main import app
from app.trading_styles import TradingStyle, style_config


class DirectDemoTests(unittest.TestCase):
    def config(self):
        return {**DEFAULT,"mode":"DEMO_AUTO","demo_direct":True,"risk_value":1,
                "profile_binding":"a"*24}

    def test_direct_is_only_for_v2_demo_auto(self):
        cfg=self.config()
        self.assertTrue(validate_config(cfg)["demo_direct"])
        for changes in ({"mode":"SHADOW"},{"version":"mtf-entry-1.0"},{"policy":"LEGACY_FIXED"}):
            with self.assertRaises(ValueError):validate_config({**cfg,**changes})
        with self.assertRaises(ValueError):validate_config(cfg,real=True)
        store=Mock()
        self.assertTrue(strategy_versions.demo_eligible(store,"a","smc","X",cfg))
        store.get.assert_not_called()
        store.get.return_value=None
        self.assertFalse(strategy_versions.demo_eligible(store,"a","smc","X",{**cfg,"demo_direct":False}))

    def test_v3_direct_all_styles_still_requires_demo_mode_and_versions(self):
        store=Mock()
        for style in TradingStyle:
            cfg={**self.config(),**style_config(style),"mode":"DEMO_AUTO","demo_direct":True}
            self.assertTrue(validate_config(cfg)["demo_direct"])
            self.assertTrue(strategy_versions.demo_eligible(store,"a","smc","X",cfg))
            store.get.assert_not_called()
            with self.assertRaises(ValueError):validate_config(cfg,real=True)
            with self.assertRaises(ValueError):validate_config({**cfg,"mode":"SHADOW"})
            self.assertFalse(strategy_versions.demo_eligible(store,"a","smc","X",{**cfg,"style_version":"bad"}))
            self.assertFalse(strategy_versions.demo_eligible(store,"a","smc","X",{**cfg,"mode":"SHADOW"}))
            store.get.return_value=None
            self.assertFalse(strategy_versions.demo_eligible(store,"a","smc","X",{**cfg,"demo_direct":False}))
            store.reset_mock()

    def test_v3_direct_api_requires_verified_demo_and_confirmation(self):
        key=("a","smc","X");view={"demo_verified":True,"account_mode":"DEMO"}
        cfg={**self.config(),**style_config("SCALPING"),"mode":"DEMO_AUTO","demo_direct":True}
        store=Mock();store.save_config.return_value=1
        profile={"binding":"a"*24,"cost":{"model":None}}
        headers={"Origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
        body={"expected_revision":0,"config":cfg,"confirmation":"DIRECT DEMO"}
        with patch("app.bot_api.scope",return_value=(key,view,False,store)), \
             patch("app.bot_api.research_profile",return_value=profile), \
             patch("app.bot_api.snapshot",return_value={"instrument_binding":"a"*24}), \
             patch("app.bot_api.state.command"):
            client=TestClient(app)
            self.assertEqual(client.post("/api/demo/smc/bot/config",headers=headers,
                                         json={**body,"confirmation":""}).status_code,422)
            response=client.post("/api/demo/smc/bot/config",headers=headers,json=body)
            self.assertEqual(response.status_code,200,response.text)
        with patch("app.bot_api.scope",return_value=(key,{**view,"demo_verified":False},False,store)):
            self.assertEqual(TestClient(app).post("/api/demo/smc/bot/config",headers=headers,json=body).status_code,422)
        with patch("app.bot_api.scope",return_value=(key,view,True,store)):
            self.assertEqual(TestClient(app).post("/api/demo/smc/bot/config",headers=headers,json=body).status_code,422)

    def test_api_requires_explicit_confirmation_and_verified_demo(self):
        key=("a","smc","X")
        view={"demo_verified":True,"account_mode":"DEMO"}
        store=Mock();store.save_config.return_value=1
        profile={"binding":"a"*24,"cost":{"model":None}}
        snap={"instrument_binding":"a"*24}
        headers={"Origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
        body={"expected_revision":0,"config":self.config()}
        with patch("app.bot_api.scope",return_value=(key,view,False,store)), \
             patch("app.bot_api.research_profile",return_value=profile), \
             patch("app.bot_api.snapshot",return_value=snap), patch("app.bot_api.state.command") as command:
            client=TestClient(app)
            self.assertEqual(client.post("/api/demo/smc/bot/config",headers=headers,json=body).status_code,422)
            command.assert_not_called()
            response=client.post("/api/demo/smc/bot/config",headers=headers,json={**body,"confirmation":"DIRECT DEMO"})
            self.assertEqual(response.status_code,200,response.text)
            command.assert_called_once_with("smc",False)
        with patch("app.bot_api.scope",return_value=(key,{**view,"demo_verified":False},False,store)):
            response=TestClient(app).post("/api/demo/smc/bot/config",headers=headers,
                                         json={**body,"confirmation":"DIRECT DEMO"})
            self.assertEqual(response.status_code,422)
