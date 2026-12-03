"""Signal-only labels and separately modeled taker execution; no order client."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from math import fsum, isfinite
from typing import Literal, Sequence

from .features import Book, HORIZONS_SECONDS

SECOND_NS = 10**9


@dataclass(frozen=True)
class BookEvent:
    received_ns: int
    # Change epoch on a detected gap, socket restart, checksum failure or clock regression.
    epoch: str
    book: Book


class BookTimeline:
    def __init__(self, events: Sequence[BookEvent]):
        self.events = tuple(events)
        self.times = tuple(event.received_ns for event in self.events)
        if any(a > b for a, b in zip(self.times, self.times[1:])):
            raise ValueError("Non-monotonic receipt timeline; segment before replay")
        last, seen = None, set()
        for event in self.events:
            if event.epoch != last:
                if event.epoch in seen:
                    raise ValueError("An interrupted epoch cannot be rejoined")
                seen.add(event.epoch)
                last = event.epoch

    def known_at(self, now_ns: int, max_age_ns: int) -> BookEvent | None:
        i = bisect_right(self.times, now_ns) - 1
        if i >= 0 and now_ns - self.times[i] <= max_age_ns:
            return self.events[i]
        return None

    def returns(self, decision_ns: int, *, max_age_ns: int,
                horizons: tuple[int, ...] = HORIZONS_SECONDS) -> dict[int, float | None]:
        """Mid at or before each target horizon, not the next quote after it."""
        if max_age_ns < 0 or any(s <= 0 for s in horizons):
            raise ValueError("Invalid staleness or horizon")
        start = self.known_at(decision_ns, max_age_ns)
        result = {}
        for sec in horizons:
            end = self.known_at(decision_ns + sec * SECOND_NS, max_age_ns)
            result[sec] = (
                end.book.mid / start.book.mid - 1 if start and end and start.epoch == end.epoch
                else None
            )
        return result


@dataclass(frozen=True)
class TakerFill:
    quantity: float
    average_price: float
    gross_notional: float
    commission: float


def walk_taker(book: Book, *, side: Literal["buy", "sell"], quantity: float,
               commission: float, slippage: float, spread_multiplier: float = 1.0,
               ) -> TakerFill | None:
    """Walk observed L2. Widen all execution prices about the original mid if stressed.

    No size outside the captured book is assumed. The real spread is already
    embedded in quotes and is not charged a second time.
    """
    if side not in ("buy", "sell") or not all(
        isfinite(v) for v in (quantity, commission, slippage, spread_multiplier)
    ) or not (quantity > 0 and 0 <= commission < 1 and 0 <= slippage < 1
              and spread_multiplier >= 1):
        raise ValueError("Invalid taker fill parameters")
    levels = book.asks if side == "buy" else book.bids
    if quantity > fsum(size for _, size in levels):
        return None
    remaining, costs = quantity, []
    for price, size in levels:
        take = min(remaining, size)
        widened = book.mid + (price - book.mid) * spread_multiplier
        if widened <= 0:
            return None
        px = widened * (1 + slippage if side == "buy" else 1 - slippage)
        costs.append(take * px)
        remaining -= take
        if remaining <= 0:
            break
    gross = fsum(costs)
    return TakerFill(quantity, gross / quantity, gross, commission * gross)
