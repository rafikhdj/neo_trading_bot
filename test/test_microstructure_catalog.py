from nautilus_trader.model.book import OrderBook
from nautilus_trader.model.enums import BookType
from nautilus_trader.persistence.catalog import ParquetDataCatalog
import pytest

from research.microstructure.catalog import project
from test.native_fixtures import instrument_for


def records():
    base = dict(symbol="BTC/EUR", session=1, exchange_ts=None)
    return [
        base | dict(recv_ns=1, frame=1, kind="book", source_type="snapshot",
                    bids=[["99", "2"]], asks=[["101", "3"]]),
        base | dict(recv_ns=2, frame=2, kind="trade", taker_side="sell",
                    price="99", qty=".01", trade_id=7),
        base | dict(recv_ns=3, frame=3, kind="book", source_type="update",
                    bids=[["100", "1"]], asks=[["101", "4"]]),
    ]


def test_native_catalog_round_trip(tmp_path):
    i = instrument_for()
    out = tmp_path / "out"
    report = project(records(), {"BTC/EUR": i}, out)
    assert report["venue_timestamp_missing"] == 3
    c = ParquetDataCatalog(str(out))
    assert len(c.quote_ticks()) == 2
    assert len(c.trade_ticks()) == 1
    deltas = c.order_book_deltas(batched=True)
    b = OrderBook(i.id, BookType.L2_MBP)
    for batch in deltas:
        b.apply_deltas(batch)
    assert b.best_bid_price().as_double() == 100
    assert b.best_ask_size().as_double() == 4
    with pytest.raises(FileExistsError):
        project(records(), {"BTC/EUR": i}, out)


def test_refuse_regressing_receipt_and_prepare_no_catalog(tmp_path):
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="Regressing"):
        project((records()[0], records()[2], records()[1]), {"BTC/EUR": instrument_for()}, out)
    assert not out.exists()
