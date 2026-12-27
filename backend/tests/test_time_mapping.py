import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from app.research_evidence import EvidenceStore
from app.time_basis_verification import TimeVerifier, TimeMappedTick, mapped_rates, wait_for_mapped_quote, bot_market_state


class TimeMappingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.store=EvidenceStore(self.root/'evidence.sqlite')
        self.now=1800000000000
        self.store.put('clock','system','test',dict(status='VERIFIED',checked_at_msc=self.now,offset_ms=5))
        self.verifier=TimeVerifier(self.store)
        self.common=dict(account_key='a',login=12,server='broker',terminal_path=str(self.root/'terminal64.exe'),
            data_path=str(self.root),build=123,symbol='X',timeframe='M1',interval=60,max_age_ms=10000)
        self.probe=patch('app.clock_reference.start_clock_probe')
        self.probe.start()

    def tearDown(self):
        self.probe.stop()
        self.tmp.cleanup()

    def sample(self,i,coordinate_offset,server_offset=7200000,**changes):
        now=self.now+i*2000
        # Each sample belongs to the same M1 bar.
        opening=self.now-10000+coordinate_offset
        tick=now+coordinate_offset-500
        native=dict(login=12,server='broker',data_path=str(self.root),build=123,symbol='X',
            sample_utc_ms=now,gmt_ms=now,trade_server_ms=now+server_offset,tick_ms=tick,bars={'M1':opening})
        native.update(changes)
        return self.verifier.check(**self.common,now_ms=now,tick_ms=tick,forming_ms=opening,
            previous_ms=opening-60000,native=native)

    def test_server_coordinates_require_multiple_native_samples(self):
        for i in range(4):
            result=self.sample(i,7200000)
            self.assertEqual(result['status']=='VERIFIED',i==3)
        self.assertEqual(result['time_offset_ms'],7200000)
        self.assertEqual(result['normalized_tick_time_msc'],self.now+6000-500)
        self.assertEqual(result['time_basis_mode'],'SERVER_CLOCK')

    def test_utc_coordinates_are_not_shifted_twice(self):
        for i in range(4):result=self.sample(i,0)
        self.assertEqual(result['status'],'VERIFIED')
        self.assertEqual(result['time_offset_ms'],0)

    def test_small_future_quote_keeps_mapping_but_is_not_live(self):
        for i in range(4):result=self.sample(i,7200000)
        now=self.now+8000
        opening=self.now-10000+7200000
        tick=now+7200000+250
        native=dict(login=12,server='broker',data_path=str(self.root),build=123,symbol='X',
            sample_utc_ms=now,gmt_ms=now,trade_server_ms=now+7200000,tick_ms=tick,bars={'M1':opening})
        result=self.verifier.check(**self.common,now_ms=now,tick_ms=tick,forming_ms=opening,
            previous_ms=opening-60000,native=native)
        self.assertTrue(result['mapping_verified'])
        self.assertEqual(result['status'],'CLOCK_MISMATCH')
        self.assertEqual(result['tick_age_ms'],-250)
        with patch('app.time_basis_verification.time.sleep') as sleep:
            self.assertTrue(wait_for_mapped_quote(result))
            sleep.assert_called_once_with(.27)

    def test_negative_server_offset_and_change_invalidate_mapping(self):
        for i in range(4):result=self.sample(i,-18000000,-18000000)
        self.assertEqual(result['time_offset_ms'],-18000000)
        result=self.sample(4,-14400000,-14400000)
        self.assertFalse(result['mapping_verified'])
        self.assertNotEqual(result['status'],'VERIFIED')

    def test_wrong_account_or_native_mismatch_clears_evidence(self):
        for i in range(4):result=self.sample(i,7200000)
        self.assertTrue(result['mapping_verified'])
        self.assertEqual(self.sample(4,7200000,login=99)['reason'],'NATIVE_BINDING_MISMATCH')
        self.assertFalse(self.sample(5,7200000)['mapping_verified'])
        self.assertEqual(self.sample(6,7200000,tick_ms=1)['reason'],'NATIVE_PYTHON_TIME_MISMATCH')

    def test_stale_quote_remains_blocked(self):
        for i in range(4):
            now=self.now+i*2000
            result=self.sample(i,7200000,tick_ms=now+7200000-50000)
        self.assertNotEqual(result['status'],'VERIFIED')

    def test_stale_quote_is_reported_separately_from_time_verification(self):
        self.assertEqual(bot_market_state({'status':'STALE'},True),'STALE')
        self.assertEqual(bot_market_state({'status':'CLOCK_MISMATCH'},True),'TIME_BASIS_UNVERIFIED')
        self.assertEqual(bot_market_state({'status':'VERIFIED'},False),'WAITING_FOR_TICK')
        self.assertEqual(bot_market_state({'status':'VERIFIED'},True),'LIVE')

    def test_missing_clock_reference_explains_future_server_coordinates(self):
        self.store.put('clock','system','test',dict(status='UNVERIFIED',checked_at_msc=self.now))
        result=self.sample(0,7200000)
        self.assertEqual(result['reason'],'SYSTEM_CLOCK_REFERENCE_REQUIRED')
        self.assertEqual(result['observation_reason'],'TICK_IN_FUTURE')
        self.assertFalse(result['mapping_verified'])

    def test_rates_and_tick_are_copied_without_mutation(self):
        raw=[dict(time=1800007200,open=1)]
        self.assertEqual(mapped_rates(raw,7200000)[0]['time'],1800000000)
        self.assertEqual(raw[0]['time'],1800007200)
        tick=NS(time_msc=1800007200123,bid=1,ask=2)
        mapped=TimeMappedTick(tick,7200000)
        self.assertEqual(mapped.time_msc,1800000000123)
        self.assertEqual(mapped.bid,1)
        self.assertEqual(tick.time_msc,1800007200123)

    def test_execution_quote_rechecks_native_binding(self):
        for i in range(4):result=self.sample(i,7200000)
        now=self.now+6000
        tick=NS(time_msc=now+7200000-500,bid=1,ask=2)
        native=dict(login=12,server='broker',symbol='X',build=123,data_path=str(self.root),
            sample_utc_ms=now,gmt_ms=now,trade_server_ms=now+7200000,tick_ms=tick.time_msc)
        args=dict(login=12,server='broker',symbol='X',build=123,data_path=str(self.root),max_age_ms=10000,now_ms=now)
        with patch('app.time_basis_verification.read_native',return_value=native):
            self.assertEqual(self.verifier.live_tick(tick,result,**args).time_msc,now-500)
        with patch('app.time_basis_verification.read_native',return_value={**native,'login':99}):
            with self.assertRaises(RuntimeError):self.verifier.live_tick(tick,result,**args)
        with patch('app.time_basis_verification.read_native',return_value=native):
            with self.assertRaises(RuntimeError):self.verifier.live_tick(tick,result,**{**args,'now_ms':now+11000})
