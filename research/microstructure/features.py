"""Pure microstructure features. A receive-time replay must supply valid inputs."""
from __future__ import annotations

from dataclasses import dataclass
from math import fsum, isfinite, log, sqrt
from statistics import median
from typing import Literal

HORIZONS_SECONDS = (1, 5, 30, 60, 300, 900, 1800, 3600, 7200)
PRIMARY_ABSORPTION_SECONDS = 7200
Level = tuple[float, float]
Side = Literal["buy", "sell"]


@dataclass(frozen=True)
class Book:
    """Best levels first; positive quantities; atomically updated snapshots."""

    bids: tuple[Level, ...]
    asks: tuple[Level, ...]

    def __post_init__(self):
        if not self.bids or not self.asks:
            raise ValueError("Both book sides must be present")
        for levels, direction in ((self.bids, -1), (self.asks, 1)):
            if any(not (isfinite(p) and isfinite(q) and p > 0 and q > 0)
                   for p, q in levels):
                raise ValueError("Invalid book level")
            if any(direction * (b[0] - a[0]) <= 0 for a, b in zip(levels, levels[1:])):
                raise ValueError("Levels must be unique and sorted best first")
        if self.bids[0][0] >= self.asks[0][0]:
            raise ValueError("Crossed or locked book")

    @property
    def mid(self) -> float:
        return (self.bids[0][0] + self.asks[0][0]) / 2

    @property
    def spread(self) -> float:
        return self.asks[0][0] - self.bids[0][0]

    @property
    def relative_spread(self) -> float:
        return self.spread / self.mid

    @property
    def microprice(self) -> float:
        b, qb = self.bids[0]
        a, qa = self.asks[0]
        return (a * qb + b * qa) / (qb + qa)

    def depth(self, levels: int = 5) -> tuple[float, float]:
        if not 1 <= levels <= min(len(self.bids), len(self.asks)):
            raise ValueError("Insufficient depth")
        return tuple(fsum(q for _, q in side[:levels]) for side in (self.bids, self.asks))

    def imbalance(self, levels: int = 1) -> float:
        bid, ask = self.depth(levels)
        return (bid - ask) / (bid + ask)


@dataclass(frozen=True)
class TradeFlow:
    buy: float
    sell: float
    count: int

    @property
    def notional(self) -> float:
        return self.buy + self.sell

    @property
    def tfi(self) -> float | None:
        return (self.buy - self.sell) / self.notional if self.notional else None


def trade_flow(trades) -> TradeFlow:
    """Aggregate one complete window of deduplicated aggressor-signed trades."""
    notionals = {"buy": [], "sell": []}
    for side, price, quantity in trades:
        if side not in notionals or not (
            isfinite(price) and isfinite(quantity) and price > 0 and quantity > 0
        ):
            raise ValueError("Unknown aggressor or invalid trade")
        notionals[side].append(price * quantity)
    return TradeFlow(fsum(notionals["buy"]), fsum(notionals["sell"]),
                     len(notionals["buy"]) + len(notionals["sell"]))


@dataclass(frozen=True)
class QuoteFlow:
    """Changes of displayed BBO, not inferred order intents or trade side."""
    bid_added: float
    bid_removed: float
    ask_added: float
    ask_removed: float
    bid_price_changed: bool
    ask_price_changed: bool

    @property
    def ofi(self) -> float:
        return self.bid_added - self.bid_removed - self.ask_added + self.ask_removed


def _side_flow(old: Level, new: Level, direction: int) -> tuple[float, float, bool]:
    change = direction * (new[0] - old[0])
    if change > 0:
        return new[1], 0.0, True
    if change < 0:
        return 0.0, old[1], True
    return max(0.0, new[1] - old[1]), max(0.0, old[1] - new[1]), False


def quote_flow(old: Book, new: Book) -> QuoteFlow:
    """Best-level OFI, measured only between consecutive trusted book states."""
    ba, br, bc = _side_flow(old.bids[0], new.bids[0], 1)
    aa, ar, ac = _side_flow(old.asks[0], new.asks[0], -1)
    return QuoteFlow(ba, br, aa, ar, bc, ac)


def realized_volatility(mids) -> float:
    """Square root of sum of squared log returns, without annualization."""
    prices = tuple(mids)
    if len(prices) < 2 or any(not isfinite(p) or p <= 0 for p in prices):
        raise ValueError("Invalid mid-price path")
    return sqrt(fsum((log(b) - log(a)) ** 2 for a, b in zip(prices, prices[1:])))


def relative_impact(initial_mid: float, final_mid: float) -> float:
    if min(initial_mid, final_mid) <= 0 or not all(map(isfinite, (initial_mid, final_mid))):
        raise ValueError("Invalid mid")
    return final_mid / initial_mid - 1


def absorption(
    *, mid_35m: float, mid_5m: float, book: Book, flow: TradeFlow,
    prior_notionals: tuple[float, ...], complete: bool,
) -> dict[str, bool]:
    """Frozen hypothesis and controls; missing inputs are not negative signals."""
    if not complete or len(prior_notionals) != 24:
        raise ValueError("Incomplete observation window")
    if any(not isfinite(v) or v < 0 for v in prior_notionals):
        raise ValueError("Invalid prior notional")
    if not isfinite(flow.notional) or min(flow.buy, flow.sell) < 0:
        raise ValueError("Invalid current flow")
    # Compare ratios directly to limit cancellation error around exact boundaries.
    relative_impact(mid_35m, mid_5m)
    impact_ratio = book.mid / mid_5m
    common = (mid_5m / mid_35m <= 0.975 and flow.notional > 0
              and flow.notional >= 2 * median(prior_notionals)
              and book.relative_spread <= 0.0015)
    signed = flow.tfi is not None and flow.tfi <= -0.40
    stable = 0.999 <= impact_ratio <= 1.0015
    return {"full": common and signed and stable, "without_tfi": common and stable,
            "without_stabilization": common and signed}
