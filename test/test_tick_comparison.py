from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

import pandas as pd

from research.tick_comparison.matched import BAR,FUNDS,MIN_QTY,Quotes,bars_from_signed_trades,fill_round_trip,intents,paired_run


def quote(rows):
    return Quotes(pd.DataFrame(rows,columns=['local_timestamp','bid_price','ask_price','bid_amount','ask_amount']))


class MatchedTests(unittest.TestCase):
    def test_receipt_cutoff_causal(self):
        frame=pd.DataFrame({'timestamp':[1,BAR-9,BAR+100],'local_timestamp':[2,BAR,BAR+102],
                            'side':['buy','sell','buy'],'id':[1,3,4],'price':[50,1,100],'amount':[1,1,1]})
        b,q=bars_from_signed_trades(frame,0)
        self.assertEqual(list(b.close.iloc[:2]),[50,100])
        self.assertEqual(q['late_events_excluded'],1)
        self.assertEqual(q['suspect_bars_at_receipt'],[1])

    def test_quote_clock_and_age(self):
        source=quote([[999_999,95,96,1,1],[1_000_000,104,100,1,1],[1_000_001,104,106,1,1],
                      [3_000_000,107,108,1,1],[5_000_001,117,118,1,1]])
        q,why=source.at(0)
        self.assertEqual((q.bid,q.ask,q.delay_us,why),(104,106,1_000_001,None))
        self.assertEqual(source.at(4_000_002)[1],"bbo_not_observed_1_to_5s")
        self.assertEqual(quote([[1_000_000,105,104,1,1]]).at(0)[1],"invalid_bbo_window")

    def test_rounding_and_commission(self):
        t=fill_round_trip(FUNDS,10_000,10_000)
        self.assertGreater(t['quantity'],MIN_QTY)
        self.assertGreaterEqual(D("100"),t['cost'])
        self.assertLess(t['net_bps'],D("-178"))
        self.assertGreater(t['net_bps'],D("-180"))
        self.assertEqual(t['gross_bps'],0)
        self.assertLess(t['no_comm_bps'],D("-19"))
        self.assertIsNone(fill_round_trip(D("1"),10_000,10_000))

    def test_paired_common_support_and_exclusion(self):
        b=pd.DataFrame({'open':list(range(100,105)),'first_event':[i*BAR+40 for i in range(5)]})
        q=quote([[1*BAR+1_000_000,100,101,.01,.01],[2*BAR+1_000_000,101,102,2,2],
                 [3*BAR+1_000_000,102,103,2,2],[4*BAR+1_000_000,103,104,2,2]])
        r,z=paired_run(b,q,[(1,2,"rule_exit"),(3,4,"rule_exit")],0)
        self.assertEqual(len(r),1)
        self.assertEqual(z['unpaired_reason_counts_may_overlap']['entry_top_size_insufficient'],1)
        self.assertEqual(r[0]['entry_bucket'],3)
        self.assertLess(r[0]['observed_bbo_gross_bps'],r[0]['same_time_mid_gross_bps'])

    def test_rule_uses_only_closed_bars_and_end_of_day(self):
        b=pd.DataFrame({'close':list(range(288))})
        class Demo:
            WARMUP=1
            @staticmethod
            def strategy(h):
                if len(h) in (1,286,287):return 1
                return -1
        self.assertEqual(intents(b,Demo,{},set()),[(1,2,"rule_exit"),(286,287,"end_of_sample")])
