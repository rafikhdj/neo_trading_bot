from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from dashboard.research_lab_data import ResearchLabData
from dashboard.research_lab_candles import build
from test.test_research_lab_data import public_fixture

class CandleTests(unittest.TestCase):
    def test_exact_ohlcv_and_long_window(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"raw"; index=Path(d)/"index"
            public_fixture(root)
            app=ResearchLabData({"actual":root})
            q={"source":"actual","pair":"BTC/EUR","start":"2026-12-03T12:10:00Z",
               "end":"2026-12-04T12:10:00Z","interval":"60","limit":"5000"}
            with patch.dict("os.environ",{"NEO_RESEARCH_LAB_INDEX_DIR":str(index)}):
                self.assertEqual(app.candles(q)["quality"]["index_pending"],1)
                build(root,index); build(root,index)
                result=app.candles(q)
                self.assertEqual(len(result["points"]),1)
                p=result["points"][0]
                self.assertEqual([p[k] for k in ("open","high","low","close","trades")],[99,109,99,109,7])
                self.assertAlmostEqual(p["volume"],1.7)
                self.assertAlmostEqual(p["buy_volume"],1.2)
                self.assertAlmostEqual(p["sell_volume"],.5)
                self.assertEqual(result["quality"]["index_pending"],0)
                self.assertEqual(result["quality"]["status"],"partial")
                self.assertTrue(result["quality"]["display_only"])
                q["start"]="2026-12-03T12:10:03Z"; q["end"]="2026-12-03T12:10:06Z"
                p=app.candles(q)["points"][0]
                self.assertEqual((p["open"],p["close"],p["trades"]),(101,103,3))
                # Raw source changes invalidate index entries until reindexing.
                path=next(root.glob("*/*.jsonl.gz")); path.write_bytes(path.read_bytes()[:-8])
                self.assertEqual(app.candles(q)["points"],[])
                build(root,index)
                self.assertEqual(app.candles(q)["points"],[])
