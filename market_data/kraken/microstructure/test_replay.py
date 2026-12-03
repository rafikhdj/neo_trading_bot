from pathlib import Path
import tempfile
import unittest
from decimal import Decimal

if __package__:
    from .collect import Book, PAIRS, Sink
    from .replay_full import ReplayError, audit
    from .test_collect import example
else:
    from collect import Book, PAIRS, Sink
    from replay_full import ReplayError, audit
    from test_collect import example


def frame(s, fake, m, n):
    import json
    from decimal import Decimal
    body=json.dumps(m,default=lambda v:str(v) if isinstance(v,Decimal) else None)
    ts=1_796_000_000_000_000_000+n
    s.append('wire',ts,n,session='test',frame=n,message=body)
    mi=s.seq
    if m.get('channel')=='book':
        if fake=='checksum':
            return
        d=m['data'][0]
        state=Book().commit('snapshot',d)
        if fake=='bbo':
            state['ask']='50000'
        s.append('quote',ts,n,session='test',frame=n,wire_seq=mi,symbol=d['symbol'],
                 source_type='snapshot',exchange_ts=None,**state)
    if m.get('channel')=='trade':
        d=m['data'][0]
        if fake!='drop_trade':
            s.append('trade',ts,n,session='test',frame=n,wire_seq=mi,symbol=d['symbol'],exchange_ts=d['timestamp'],
                     taker_side=d['side'],qty=d['qty'],price=d['price'],trade_id=d['trade_id'],ord_type=d['ord_type'])


def fixture(path,alter=None):
    s=Sink(path,0,500000)
    start=1_796_000_000_000_000_000
    s.append('startup',start,0,mode='full')
    if alter=='reconnect':
        s.append('connecting',start,0,session='failed-handshake',mode='full')
        s.append('disconnected',start,0,session='failed-handshake',reason='connection timeout')
        s.append('connecting',start,0,session='bad-frame',mode='full')
        s.append('connected',start,0,session='bad-frame',mode='full')
        s.append('wire',start,0,session='bad-frame',frame=1,message='{ malformed')
        s.append('disconnected',start,0,session='bad-frame',reason='JSONDecodeError')
    s.append('connecting',start,0,session='test',mode='full')
    s.append('connected',start,0,session='test',mode='full')
    n=0
    for ch in ('book','trade'):
        for sym in PAIRS:
            n+=1
            frame(s,None,dict(method='subscribe',success=True,result=dict(channel=ch,symbol=sym)),n)
    for sym in PAIRS:
        n+=1
        doc=example()|dict(symbol=sym)
        if alter=='checksum':
            doc['checksum']+=1
        frame(s,alter,dict(channel='book',type='snapshot',data=[doc]),n)
        if alter=='checksum':
            s.append('disconnected',start+n,n,session='test',reason='CRC failed')
            s.append('shutdown',start+n,n)
            s.close()
            return
    s.append('synchronized',start+n,n,session='test',pairs=list(PAIRS))
    for sym in PAIRS:
        n+=1
        doc=dict(symbol=sym,trade_id=1,qty='0.0100',price='45285.2',timestamp='2026-12-03T11:00:00.001Z',
                 side='sell',ord_type='market')
        frame(s,alter,dict(channel='trade',type='update',data=[doc]),n)
    s.append('disconnected',start+n+1,n+1,session='test',reason='stopped')
    s.append('shutdown',start+n+1,n+1)
    s.close()


class ReplayTests(unittest.TestCase):
    def test_strict_sealed_determinism(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);fixture(folder)
            a=audit(folder,finalized=True);b=audit(folder,finalized=True)
            self.assertEqual(a,b)
            self.assertEqual(a['counts']['checked:trade:SOL/EUR'],1)
            self.assertEqual(a['counts']['crc32:ETH/EUR'],1)

    def test_corrupt_mirror_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);fixture(folder,'bbo')
            with self.assertRaisesRegex(ReplayError,'differs'):
                audit(folder)

    def test_missing_normalized_row_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);fixture(folder,'drop_trade')
            with self.assertRaisesRegex(ReplayError,'absent'):
                audit(folder)

    def test_crc_failure_is_flagged_even_with_explicit_disconnect(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);fixture(folder,'checksum')
            self.assertEqual(audit(folder)['counts']['invalid_wire_frames'],1)
            with self.assertRaisesRegex(ReplayError,'acceptance refused'):
                audit(folder,finalized=True)

    def test_partial_refused_for_strict(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);fixture(folder)
            chunk=next(folder.glob('*/*.jsonl.gz'))
            chunk.with_suffix('.gz.partial').touch()
            self.assertEqual(audit(folder)['partial_chunks_excluded'],1)
            with self.assertRaisesRegex(ReplayError,'acceptance refused'):
                audit(folder,finalized=True)


    def test_bad_frame_and_handshake_fenced_then_reconnect(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);fixture(folder,'reconnect')
            a=audit(folder)['counts']
            self.assertEqual(a['connection_attempt_failures'],1)
            self.assertEqual(a['connection_interruptions'],1)
            self.assertEqual(a['invalid_wire_frames'],1)
            self.assertEqual(a['synchronized'],1)
            self.assertEqual(a['checked:trade:BTC/EUR'],1)
            with self.assertRaisesRegex(ReplayError,'acceptance refused'):
                audit(folder,finalized=True)

    def test_missing_chunk_detected(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);fixture(folder)
            q=next(folder.glob('*/*.jsonl.gz'))
            q.rename(q.with_name(q.name.replace('-000000.jsonl.gz','-000001.jsonl.gz')))
            with self.assertRaisesRegex(ReplayError,'missing initial chunk'):
                audit(folder)

    def test_native_decimal_without_scientific_notation(self):
        import importlib.util
        if importlib.util.find_spec('nautilus_trader') is None:
            self.skipTest('optional native pin not installed')
        if __package__:
            from .replay_nautilus import qty
        else:
            from replay_nautilus import qty
        self.assertEqual(qty('2.3E-7').as_decimal(),Decimal('2.3E-7'))
