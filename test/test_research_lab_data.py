from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from dashboard.research_lab_data import ResearchLabData, _parse_utc
from market_data.kraken.microstructure.collect import Sink


BASE = _parse_utc("2026-12-03T12:10:00Z")*1_000_000


def event(sink,kind,offset,**values):
    sink.append(kind,BASE+offset*1_000_000,offset*1_000_000,**values)


def public_fixture(root):
    sink=Sink(root,0,500000)
    event(sink,'startup',0,mode='compact')
    event(sink,'connected',0,session='first',mode='compact')
    for i,px in enumerate([99,101,101,103,103,103],start=1):
        event(sink,'quote',i*1000,session='first',symbol='BTC/EUR',bid='100',ask='102',
              bid_qty='1',ask_qty='3',wire_seq=None,checksum=10)
        event(sink,'trade',i*1000+5,session='first',symbol='BTC/EUR',taker_side='buy',
              price=str(px),qty='.2',trade_id=i,wire_seq=None)
    event(sink,'disconnected',6100,session='first',reason='network interruption')
    event(sink,'connected',6400,session='second',mode='compact')
    event(sink,'trade',6500,session='second',symbol='BTC/EUR',taker_side='sell',
          price='109',qty='.5',trade_id=20,wire_seq=None)
    event(sink,'disconnected',6600,session='second',reason='stopped')
    event(sink,'shutdown',6600)
    sink.close()
    return sink


class ResearchLabDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)
        public_fixture(self.path)
        self.app=ResearchLabData({'actual':('Public recorder',self.path)})
        self.query=dict(source="actual", pair="BTC/EUR", start="2026-12-03T12:10:00Z",end="2026-12-03T12:10:07Z")

    def tearDown(self):
        self.tmp.cleanup()

    def test_inventory_and_no_arbitrary_path(self):
        s=self.app.inventory()['sources'][0]
        self.assertEqual((s['id'],s['status'],s['days']),('actual','available',['2026-12-03']))
        with self.assertRaisesRegex(ValueError,'unknown research source'):
            self.app.explore(self.query|{'source':'/etc'})
        with self.assertRaisesRegex(ValueError,'unknown pair'):
            self.app.explore(self.query|{'pair':'XXX/EUR'})
        with self.assertRaisesRegex(ValueError,'at most 60'):
            self.app.explore(self.query|{'end':'2026-12-04T00:00:00Z'})

    def test_raw_statistics_not_chart_sample_and_segments(self):
        all_=self.app.explore(self.query)
        short=self.app.explore(self.query|{'limit':'4'})
        self.assertEqual(short['quality']['events_native'],13)
        self.assertEqual(short['quality']['statistics'],all_['quality']['statistics'])
        self.assertEqual(short['quality']['checksum']['status'],'recorder_only')
        self.assertEqual(len(short['points']),4)
        one=all_['points'][0]
        self.assertAlmostEqual(one['spread'],2/101*10000)
        self.assertAlmostEqual(one['microprice'],100.5)
        self.assertAlmostEqual(one['obi'],-.5)
        self.assertIsNone(one['depth'])
        self.assertIsNone(one['duration'])
        self.assertIsNone(all_['points'][1]['duration'])
        self.assertEqual(all_['points'][3]['duration'],1.0)
        self.assertEqual(all_['metric_windows']['tfi_seconds'],60)
        last=short['points'][-1]
        self.assertGreater(last['segment'],one['segment'])
        self.assertNotIn('mid',last)  # No quote carried from an earlier connection.
        self.assertAlmostEqual(last['cvd'],-.5)
        self.assertIsNone(last['tfi'])
        self.assertEqual(last['kind'],'trade')

    def test_distribution_uses_only_previous_native_stream(self):
        x=self.app.explore(self.query)['points']
        anchor=x[11]['i']
        y=self.app.distribution(self.query|{'metric':'trade_price','event':str(anchor),'window':'5'})
        self.assertEqual((y['native_stream'],y['current_value'],y['count']),('trade',103.,5))
        self.assertAlmostEqual(y['rank'],.8) # [99,101,101,103,103]: three lower plus half of two tied.
        self.assertAlmostEqual(y['median'],101)
        self.assertAlmostEqual(y['quantiles']['p95'],103)
        self.assertAlmostEqual(sum(b['count'] for b in y['bins']),5)
        z=self.app.distribution(self.query|{'metric':'trade_price','event':str(x[10]['i']),'window':'5'})
        self.assertIsNone(z['current_value'])  # point is a quote, not the native trade stream.
        self.assertEqual(z['count'],5)
        y=self.app.distribution(self.query|{'metric':'trade_price','event':str(x[-1]['i']),'window':'5'})
        self.assertEqual((y['current_value'],y['count']), (109.,0))

    def test_inventory_audit_marks_missing_and_partial_ranges(self):
        folder=next(self.path.iterdir())
        partial=folder/'1215-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-000001.jsonl.gz.partial'
        partial.write_bytes(b'not sealed')
        d=self.app.quality({'source':'actual','day':'2026-12-03'})
        self.assertEqual(d['status'],'archive_manifest')
        self.assertEqual((d['sealed_slots'],d['expected_slots'],d['partial_chunks']), (1,288,1))
        self.assertEqual(d['checksum']['status'],'not_scanned')
        self.assertTrue(any(g['reason']=='unsealed_chunk' for g in d['gaps']))

    def test_corrupted_chunk_discards_even_previously_read_rows(self):
        gzip_file=next(self.path.glob('*/*.jsonl.gz'))
        content=gzip_file.read_bytes()
        gzip_file.write_bytes(content[:-8])  # gzip EOF/CRC must be validated.
        x=self.app.explore(self.query)
        self.assertEqual(x['points'],[])
        self.assertEqual(x['quality']['counts']['corrupted_chunks'],1)
        self.assertEqual(x['quality']['counts'].get('quotes',0),0)
        self.assertTrue(any(g['reason']=='corrupted_sealed_chunk' for g in x['quality']['gaps']))

    def test_no_trust_in_partial_and_no_active_session_deduction(self):
        gz=next(self.path.glob('*/*.jsonl.gz'))
        gz.rename(gz.with_suffix('.gz.partial'))
        x=self.app.explore(self.query)
        self.assertEqual(x['points'],[])
        self.assertEqual(x['quality']['status'],'no_data')
        self.assertEqual(x['quality']['partial_chunks'],1)

    def test_bad_checksum_reported_and_mirror_not_displayed(self):
        from market_data.kraken.microstructure.test_collect import example
        from decimal import Decimal
        import json
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            sink=Sink(root,0,500000)
            event(sink,'startup',0,mode='full')
            event(sink,'connected',0,session='crc',mode='full')
            snapshot=example()|{'symbol':'BTC/EUR'}
            v=json.dumps({'channel':'book','type':'snapshot','data':[snapshot]},default=lambda x:str(x) if isinstance(x,Decimal) else x)
            event(sink,'wire',100,session='crc',message=v)
            ref=sink.seq
            event(sink,'quote',100,session='crc',symbol='BTC/EUR',bid='45283.5',ask='45285.2',
                  bid_qty='0.10000000',ask_qty='0.00100000',wire_seq=ref,checksum=3310070434)
            snapshot["checksum"]+=1
            invalid=json.dumps({'channel':'book','type':'snapshot','data':[snapshot]},default=lambda x:str(x))
            event(sink,'wire',200,session='crc',message=invalid)
            ref=sink.seq
            event(sink,'quote',200,session='crc',symbol='BTC/EUR',bid='45283.5',ask='45285.2',
                  bid_qty='0.10000000',ask_qty='0.00100000',wire_seq=ref,checksum=3310070435)
            event(sink,'disconnected',210,session='crc',reason='CRC mismatch')
            event(sink,'shutdown',215)
            sink.close()
            x=ResearchLabData({'actual':('Full archive',root)}).explore(self.query)
            self.assertEqual(len(x['points']),1)
            self.assertIsNotNone(x['points'][0]['depth'])
            self.assertEqual(x['quality']['checksum']['status'],'anomaly')
            self.assertEqual(x['quality']['checksum']['verified'],1)
            self.assertEqual(x['quality']['checksum']['failed'],1)
            self.assertEqual(x['quality']['counts']['records_quarantined_after_wire_anomaly'],1)
