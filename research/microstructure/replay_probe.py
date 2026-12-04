"""Read-only Nautilus replay, tick/L2 by default; candles require explicit selection."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd
from nautilus_trader.backtest.config import BacktestEngineConfig
from nautilus_trader.backtest.engine import BacktestEngine
from nautilus_trader.config import LoggingConfig, StrategyConfig
from nautilus_trader.model.book import OrderBook
from nautilus_trader.model.data import OrderBookDeltas
from nautilus_trader.model.enums import AccountType, AggressorSide, BookType, OmsType
from nautilus_trader.model.objects import Money
from nautilus_trader.persistence.catalog import ParquetDataCatalog
from nautilus_trader.trading.strategy import Strategy

from trading.data import bar_type


class Probe(Strategy):
    """Consumes actual native events without any order path."""

    def __init__(self, instrument, mode, minutes):
        super().__init__(StrategyConfig())
        self.instrument_id = instrument.id
        self.mode = mode
        self.bar_kind = bar_type(instrument.id, minutes)
        self.counts = Counter()
        self.base = defaultdict(Decimal)
        self.notional = defaultdict(Decimal)
        self.book = OrderBook(instrument.id, BookType.L2_MBP)

    def on_start(self):
        if self.mode == "candles":
            self.subscribe_bars(self.bar_kind)
        else:
            self.subscribe_trade_ticks(self.instrument_id)
            self.subscribe_quote_ticks(self.instrument_id)
            self.subscribe_order_book_deltas(self.instrument_id, BookType.L2_MBP, managed=False)

    def on_bar(self, bar):
        self.counts["bars"] += 1
        self.base["unsigned_bar"] += bar.volume.as_decimal()

    def on_trade_tick(self, trade):
        self.counts["trade_ticks"] += 1
        side = {AggressorSide.BUYER: "buy", AggressorSide.SELLER: "sell"}[trade.aggressor_side]
        qty = trade.size.as_decimal()
        self.base[side] += qty
        self.notional[side] += qty * trade.price.as_decimal()

    def on_quote_tick(self, quote):
        self.counts["quote_ticks"] += 1

    def on_order_book_deltas(self, deltas):
        self.counts["book_batches"] += 1
        self.book.apply_deltas(deltas)


def run(catalog, instrument_id, start, end, *, mode="tick", minutes=5):
    left, right = pd.Timestamp(start), pd.Timestamp(end)
    if left.tz is None or right.tz is None or not left < right or right - left > pd.Timedelta(minutes=20):
        raise ValueError("This probe requires a timezone and a bounded period of at most 20 minutes")
    if mode not in {"tick", "candles"}:
        raise ValueError("Unknown mode")
    inst = max((x for x in catalog.instruments() if str(x.id) == instrument_id), key=lambda x:x.ts_init)
    kw = dict(instrument_ids=[instrument_id], start=left.value, end=right.value - 1)
    if mode == "tick":
        raw = catalog.order_book_deltas(batched=False, **kw)
        groups = [OrderBookDeltas.batch(raw) if raw else [],
                  catalog.quote_ticks(**kw), catalog.trade_ticks(**kw)]
        if not all(groups) or not groups[0][0].is_snapshot:
            raise ValueError("Tick mode requires trades, quotes, and a starting L2 snapshot; no candle fallback")
    else:
        groups = [catalog.bars(bar_types=[str(bar_type(inst.id, minutes))],
                               start=left.value, end=right.value - 1)]
        if not groups[0]:
            raise ValueError("No requested candle stream in this range")
    engine = BacktestEngine(BacktestEngineConfig(logging=LoggingConfig(bypass_logging=True)))
    actor = Probe(inst, mode, minutes)
    try:
        # This probe diagnoses observable inputs, not order execution.
        engine.add_venue(inst.id.venue, OmsType.NETTING, AccountType.CASH,
                         [Money(1000, inst.quote_currency), Money(0, inst.base_currency)],
                         book_type=BookType.L2_MBP if mode == "tick" else BookType.L1_MBP,
                         bar_execution=False, trade_execution=False, allow_cash_borrowing=False)
        engine.add_instrument(inst)
        for group in groups:
            engine.add_data(group)
        engine.add_strategy(actor)
        engine.run()
        if actor.is_faulted:
            raise RuntimeError("Probe faulted")
        expected = ({"book_batches":len(groups[0]), "quote_ticks":len(groups[1]), "trade_ticks":len(groups[2])}
                    if mode == "tick" else {"bars":len(groups[0])})
        if actor.counts != expected:
            raise RuntimeError(f"Native callback counts differ: {actor.counts!r} vs {expected!r}")
        return {"mode":mode, "instrument":instrument_id, "observed":dict(actor.counts),
                "executed_base_volume": {k:str(v) for k,v in actor.base.items()},
                "executed_quote_notional": {k:str(v) for k,v in actor.notional.items()},
                "final_displayed_bbo_size": {
                    "bid": str(actor.book.best_bid_size()), "ask": str(actor.book.best_ask_size())
                } if mode == "tick" else None,
                "diagnostic_only": True}
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("instrument")
    parser.add_argument("start")
    parser.add_argument("end")
    parser.add_argument("--mode", choices=("tick", "candles"), default="tick")
    parser.add_argument("--minutes", type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(run(ParquetDataCatalog(str(args.catalog.resolve())), args.instrument,
                         args.start, args.end, mode=args.mode, minutes=args.minutes), indent=2))


if __name__ == "__main__":
    main()
