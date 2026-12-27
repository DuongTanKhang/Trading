import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from app import demo_cost_assumption as dc
from app.bot_store import DEFAULT, validate_config
from app.instrument_profile import ProfileMonitor, SPEC_FIELDS, approve_policy, discover, resolved_risk
from app.research_evidence import EvidenceStore


def instrument():
    data={k:1 for k in SPEC_FIELDS}
    data.update(name="X",description="Test",currency_base="X",currency_profit="USD",currency_margin="USD",
                trade_mode=4,order_mode=49,filling_mode=1,trade_exemode=2)
    return NS(**data)


class DemoCostTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=EvidenceStore(Path(self.tmp.name)/"evidence.sqlite")

    def tearDown(self):self.tmp.cleanup()

    def test_assumption_is_scoped_revocable_and_not_real(self):
        info=instrument()
        p=discover("a","X","broker",info,"USD",{},None,self.store)
        approve_policy(p,p["fingerprint"],self.store)
        monitor=ProfileMonitor(self.store)
        args=dict(account_key="a",slot="smc",symbol="X",server="broker",info=info,currency="USD",
                  base={},deals=[],fills=[],now_msc=1800000000000)
        p=monitor.update(**args,allow_demo_assumption=True)
        self.assertIsNone(p["binding"])
        dc.set_enabled(p["cost_scope"],p["fingerprint"],True,self.store)
        monitor.cache.clear()
        p=monitor.update(**args,allow_demo_assumption=True)
        self.assertEqual(p["status"],"DEMO_ASSUMED_BINDING")
        cfg=resolved_risk({},p)
        self.assertTrue(dc.valid_execution(cfg,self.store))
        self.assertFalse(dc.current(p["cost_scope"],"other","USD",self.store))
        monitor.cache.clear()
        real=monitor.update(**args,allow_demo_assumption=True,research_only=True)
        self.assertIsNone(real["binding"])
        dc.set_enabled(p["cost_scope"],p["fingerprint"],False,self.store)
        self.assertFalse(dc.valid_execution(cfg,self.store))

    def test_real_config_rejects_assumed_model(self):
        cfg={**DEFAULT,"cost_model":dict(dc.MODEL)}
        self.assertEqual(validate_config(cfg)["cost_model"],dc.MODEL)
        with self.assertRaises(ValueError):validate_config(cfg,real=True)
        with self.assertRaises(ValueError):validate_config({**cfg,"cost_model":{**dc.MODEL,"verified":True}})
