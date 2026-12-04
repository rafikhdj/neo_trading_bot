import pandas as pd
import pytest
from nautilus_trader.persistence.catalog import ParquetDataCatalog

from research.microstructure.catalog import project
from research.microstructure.replay_probe import run
from test.native_fixtures import history, instrument_for, native_data
from test.test_microstructure_catalog import records


def test_native_tick_default_uses_signed_volume_and_rebuilt_depth(tmp_path):
    i = instrument_for()
    out = tmp_path / "out"
    project(records(), {"BTC/EUR":i}, out)
    c = ParquetDataCatalog(str(out))
    result = run(c, str(i.id), "1970-01-01T00:00:00Z", "1970-01-01T00:00:01Z")
    assert result["mode"] == "tick"
    assert result["observed"] == {"book_batches":2, "quote_ticks":2, "trade_ticks":1}
    assert float(result["executed_base_volume"]["sell"]) == .01
    assert float(result["final_displayed_bbo_size"]["ask"]) == 4


def test_candles_explicit_and_no_implicit_fallback(tmp_path):
    i = instrument_for()
    c = ParquetDataCatalog(str(tmp_path))
    _, bars, _ = native_data(history()[:2], i)
    c.write_data([i, *bars])
    start = pd.Timestamp(bars[0].ts_init, unit="ns", tz="UTC")
    end = pd.Timestamp(bars[-1].ts_init+1, unit="ns", tz="UTC")
    with pytest.raises(ValueError, match="no candle fallback"):
        run(c, str(i.id), start, end)
    assert run(c, str(i.id), start, end, mode="candles")["observed"] == {"bars":2}
