from decimal import Decimal as D
import gzip
from pathlib import Path
import tempfile
import unittest

from research.tick_comparison.depth_sensitivity import snapshots, walk_buy, walk_sell
from research.tick_comparison.matched import Quote, hashfile


class TestDepth(unittest.TestCase):
    def test_walk_depth_and_reject_insufficient(self):
        bids=[(100.0,0.2),(99.0,2.0)]
        asks=[(101.0,0.2),(102.0,2.0)]
        self.assertIsNone(walk_sell(D("3"),bids))
        self.assertIsNone(walk_buy(D("100000"),asks))
        size,spend=walk_buy(D("100"),asks)
        self.assertGreater(size,D("0.2"))
        self.assertLess(spend*D("1.008"),D("100"))
        self.assertLess(walk_sell(size,bids),size*D("100"))

    def test_apply_batches_and_bbo_exact_reconciliation(self):
        text="exchange,symbol,timestamp,local_timestamp,is_snapshot,side,price,amount\n"
        raw=[
            "kraken,BTC/EUR,1,1,false,bid,99,4",
            "kraken,BTC/EUR,2,2,true,bid,99,1",
            "kraken,BTC/EUR,2,2,true,ask,101,2",
            "kraken,BTC/EUR,3,3,false,ask,101,0",
            "kraken,BTC/EUR,3,3,false,ask,102,2",
            "kraken,BTC/EUR,4,4,false,bid,99,2",
            "kraken,BTC/EUR,5,5,true,bid,104,4",
            "kraken,BTC/EUR,5,5,true,ask,106,5",
        ]
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'data.csv.gz'
            p.write_bytes(gzip.compress((text+'\n'.join(raw)+'\n').encode()))
            p.with_suffix('.gz.headers').write_text('x-amz-meta-md5: '+hashfile(p,'md5')+'\n')
            q={2:Quote(99.,101.,1.,2.,1),3:Quote(99.,102.,1.,2.,1),
               4:Quote(99.,102.,8.,2.,1),5:Quote(104.,106.,4.,5.,1)}
            books,info,_=snapshots(p,q)
            self.assertEqual(set(books),{2,3,5})
            self.assertEqual(info['quote_depth_bbo_mismatch'],1)
            self.assertEqual(info['ignored_rows_before_snapshot'],1)
            self.assertEqual(info['snapshot_reset'],2)
            self.assertEqual(books[5]['bid'],[(104.,4.)])
