"""Project one independently validated, bounded L2 sample into native Parquet."""
from __future__ import annotations

import argparse
from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
import tempfile

import pandas as pd
from nautilus_trader.model.data import BookOrder, OrderBookDelta, OrderBookDeltas, QuoteTick, TradeTick
from nautilus_trader.model.enums import AggressorSide, BookAction, OrderSide, RecordFlag
from nautilus_trader.model.identifiers import TradeId
from nautilus_trader.persistence.catalog import ParquetDataCatalog


def _price(instrument, value):
    out = instrument.make_price(Decimal(value))
    if out.as_decimal() != Decimal(value):
        raise ValueError(f"{instrument.id}: price would lose precision: {value}")
    return out


def _qty(instrument, value):
    out = instrument.make_qty(Decimal(value))
    if out.as_decimal() != Decimal(value):
        raise ValueError(f"{instrument.id}: quantity would lose precision: {value}")
    return out


def project(records, instruments, out: Path, *, max_records: int = 100_000):
    """Call only for the output of strict finalized wire audit.

    Separate Parquet partitions are derived, not a replacement for raw lineage.
    This importer intentionally rejects large captures until bounded production
    compaction/write partitioning has been validated.
    """
    out = Path(out)
    if out.exists():
        raise FileExistsError(out)
    state, batches, quotes, trades = {}, defaultdict(list), defaultdict(list), defaultdict(list)
    previous = -1
    count, missing_exchange = 0, 0
    for count, event in enumerate(records, 1):
        if count > max_records:
            raise ValueError("Sample exceeds bounded trial size")
        symbol = event["symbol"]
        instrument = instruments[symbol]
        iid = instrument.id
        received = event["recv_ns"]
        if received < previous:
            raise ValueError("Regressing receive clock")
        previous = received
        ts = event["exchange_ts"]
        # Native objects require an integer event time. Missing venue times use
        # receipt for this projection only; canonical/audit provenance stays null.
        missing_exchange += ts is None
        timestamp = pd.Timestamp(ts).value if ts else received
        if event["kind"] == "trade":
            side = {"buy": AggressorSide.BUYER, "sell": AggressorSide.SELLER}[event["taker_side"]]
            trades[symbol].append(TradeTick(iid, _price(instrument, event["price"]),
                                           _qty(instrument, event["qty"]), side,
                                           TradeId(str(event["trade_id"])), timestamp, received))
            continue
        if event["kind"] != "book":
            raise ValueError("Unexpected audited event")
        seq = event["frame"]
        session = event["session"]
        levels = {
            (side, Decimal(p)): (p, q)
            for key, side in (("bids", OrderSide.BUY), ("asks", OrderSide.SELL))
            for p, q in event[key]
        }
        snapshot = event["source_type"] == "snapshot"
        previous_session, old = state.get(symbol, (None, {}))
        if not snapshot and session != previous_session:
            raise ValueError("Missing new-session snapshot")
        changes = []
        if snapshot:
            old = {}
        for key in old.keys() - levels.keys():
            changes.append((BookAction.DELETE, key, old[key]))
        for key, level in levels.items():
            prior = old.get(key)
            if prior is None or Decimal(prior[1]) != Decimal(level[1]):
                changes.append((BookAction.ADD if prior is None else BookAction.UPDATE, key, level))
        changes.sort(key=lambda c: (c[0] != BookAction.DELETE, c[1]))
        deltas = [OrderBookDelta.clear(iid, seq, timestamp, received)] if snapshot else []
        for n, (action, (side, _), (price, size)) in enumerate(changes):
            flags = int(RecordFlag.F_MBP) | (int(RecordFlag.F_SNAPSHOT) if snapshot else 0)
            if n == len(changes) - 1:
                flags |= int(RecordFlag.F_LAST)
            order = BookOrder(side, _price(instrument, price), _qty(instrument, size), 0)
            deltas.append(OrderBookDelta(iid, action, order, flags, seq, timestamp, received))
        if deltas:
            batches[symbol].append(OrderBookDeltas(iid, deltas))
        bid, ask = event["bids"][0], event["asks"][0]
        quotes[symbol].append(QuoteTick(iid, _price(instrument, bid[0]), _price(instrument, ask[0]),
                                        _qty(instrument, bid[1]), _qty(instrument, ask[1]),
                                        timestamp, received))
        state[symbol] = session, levels
    if not count:
        raise ValueError("Empty input; no catalog written")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        staged = Path(tmp) / "catalog"
        catalog = ParquetDataCatalog(str(staged.resolve()))
        catalog.write_data([instruments[s] for s in sorted(state)])
        for group in (quotes, trades, batches):
            for values in group.values():
                catalog.write_data(values)
        report = {"canonical_records": count, "venue_timestamp_missing": missing_exchange, "pairs": {
            s: {"quotes": len(quotes[s]), "trades": len(trades[s]),
                "book_delta_batches": len(batches[s])} for s in sorted(state)}}
        (staged / "microstructure-projection.json").write_text(json.dumps(report, indent=2))
        staged.rename(out)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audited_events", type=Path)
    parser.add_argument("instrument_catalog", type=Path)
    parser.add_argument("output_catalog", type=Path)
    args = parser.parse_args()
    source = ParquetDataCatalog(str(args.instrument_catalog.resolve()))
    instruments = {x.id.symbol.value if "/" in x.id.symbol.value else x.id.symbol.value.removesuffix("EUR") + "/EUR": x
                   for x in source.instruments() if x.id.venue.value == "KRAKEN"}
    with args.audited_events.open() as f:
        print(json.dumps(project((json.loads(x) for x in f), instruments, args.output_catalog), indent=2))


if __name__ == "__main__":
    main()
