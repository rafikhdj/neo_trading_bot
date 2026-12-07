"""Offline, independent A/B replay of a frozen spot entry.

Depth IOC with visible-size caps, modeled adverse slippage and taker costs.
A new exit intent cannot fill on its decision tick. An incomplete/invalid
tape never manufactures a fill or a realized round-trip P&L.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from typing import Iterable

D = Decimal
ZERO = D(0)


def _decimal(value):
    x = D(str(value))
    if not x.is_finite():
        raise ValueError("nonfinite monetary input")
    return x


@dataclass(frozen=True)
class FrozenEntry:
    ts_ns: int
    quantity: float
    notional_eur: float
    fees_eur: float
    score: float
    zscores: tuple[float, ...] = ()
    weights: tuple[float, ...] = ()


@dataclass(frozen=True)
class ExitTick:
    ts_ns: int
    bids: tuple[tuple[float, float], ...]
    asks: tuple[tuple[float, float], ...]
    score: float | None = None
    zscores: tuple[float, ...] = ()
    book_valid: bool = True
    risk_flag: bool = False
    quote_ts_ns: int | None = None  # None means this event is a new depth observation.


@dataclass(frozen=True)
class ExitConfig:
    fee: float = .008
    slippage_bps: float = 10.
    latency_ns: int = 1_000_000_000
    max_wait_ns: int = 5_000_000_000
    max_hold_ns: int = 1_800_000_000_000
    max_quote_age_ns: int = 2_000_000_000
    max_spread_bps: float | None = 25.
    loss_limit_eur: float | None = 5.
    invalid_score: float | None = -1.
    relative_score_drop: float | None = None
    relative_anchor: str = "entry"
    a_profit_margin_eur: float = 0.
    b_hold_score_min: float | None = 0.
    b_target_eur: float | None = 5.
    b_trailing_eur: float | None = 1.
    record_ticks: bool = True


@dataclass(frozen=True)
class ExitFill:
    ts_ns: int
    quantity: D
    gross_proceeds_eur: D
    fee_eur: D


@dataclass(frozen=True)
class ExitDecision:
    ts_ns: int
    action: str
    remaining_quantity: D
    score: float | None
    zscores: tuple[float, ...]
    liquidation_pnl_eur: D | None


@dataclass(frozen=True)
class ExitResult:
    policy: str
    entry: FrozenEntry
    status: str
    reason: str | None
    trigger_ts_ns: int | None
    score_at_trigger: float | None
    zscores_at_trigger: tuple[float, ...]
    score_at_final_fill: float | None
    zscores_at_final_fill: tuple[float, ...]
    pnl_gross_eur: D | None
    pnl_net_eur: D | None
    open_quantity: D
    net_proceeds_eur: D
    estimated_remaining_liquidation_pnl_eur: D | None
    fills: tuple[ExitFill, ...]
    trace: tuple[ExitDecision, ...]


def _config(c):
    if not (0 <= _decimal(c.fee) < 1 and 0 <= _decimal(c.slippage_bps) < 10000):
        raise ValueError("invalid taker costs")
    if min(c.latency_ns, c.max_wait_ns, c.max_quote_age_ns) < 0 or c.max_hold_ns <= 0:
        raise ValueError("negative latency/wait or nonpositive max hold")
    if c.relative_anchor not in {"entry", "peak"}:
        raise ValueError("relative_anchor must be entry or peak")
    for x in (c.a_profit_margin_eur, c.max_spread_bps, c.loss_limit_eur,
              c.relative_score_drop, c.b_target_eur, c.b_trailing_eur):
        if x is not None and _decimal(x) < 0:
            raise ValueError("negative risk or profit magnitude")
    for x in (c.invalid_score, c.b_hold_score_min):
        if x is not None and not isfinite(x):
            raise ValueError("nonfinite score threshold")


def _book(t, config):
    if t.quote_ts_ns is not None and not 0 <= t.ts_ns-t.quote_ts_ns <= config.max_quote_age_ns:
        return None
    if not t.book_valid or not t.bids or not t.asks:
        return None
    try:
        bids, asks = [tuple((_decimal(p), _decimal(q)) for p, q in levels)
                      for levels in (t.bids, t.asks)]
    except (ValueError, ArithmeticError, TypeError):
        return None
    if (any(p <= 0 or q <= 0 for p, q in (*bids, *asks))
            or any(lhs[0] <= rhs[0] for lhs, rhs in zip(bids, bids[1:]))
            or any(lhs[0] >= rhs[0] for lhs, rhs in zip(asks, asks[1:]))
            or bids[0][0] >= asks[0][0]):
        return None
    spread_bps = 20000*(asks[0][0]-bids[0][0])/(asks[0][0]+bids[0][0])
    return bids, spread_bps


def _walk(bids, qty, slippage):
    """Use each level once. No fill beyond available displayed price levels."""
    left, gross = qty, ZERO
    for px, size in bids:
        filled = min(left, size)
        left -= filled
        gross += filled*px*(1-slippage)
        if not left:
            break
    return qty-left, gross


class _Replay:
    def __init__(self, mode, entry, config):
        self.mode, self.entry, self.config = mode, entry, config
        self.left = _decimal(entry.quantity)
        self.basis = _decimal(entry.notional_eur)
        self.entry_fee = _decimal(entry.fees_eur)
        self.total_gross = self.total_fees = ZERO
        self.fee = _decimal(config.fee)
        self.slip = _decimal(config.slippage_bps)/10000
        self.peak_score = entry.score
        self.peak_pnl = None
        self.mark = None
        self.reason = self.trigger = self.pending = self.final_tick = None
        self.fills, self.trace = [], []

    @property
    def total_net(self):
        return self.total_gross-self.total_fees

    def _record(self, t, action):
        self.trace.append(ExitDecision(t.ts_ns, action, self.left, t.score, t.zscores, self.mark))

    def step(self, t, book):
        if not self.left:
            return
        c, score = self.config, t.score
        if score is not None:
            self.peak_score = max(self.peak_score, score)
        qty, gross = _walk(book[0], self.left, self.slip) if book else (ZERO, ZERO)
        self.mark = self.total_net+gross*(1-self.fee)-self.basis-self.entry_fee if qty == self.left else None
        if c.record_ticks:
            self._record(t, "mark")
        if self.pending is not None:
            elapsed = t.ts_ns-self.pending
            if elapsed > c.latency_ns+c.max_wait_ns:
                self._record(t, "cancel_timeout")
                self.pending = None
            elif (elapsed >= c.latency_ns and elapsed > 0
                  and t.quote_ts_ns in (None, t.ts_ns)):
                if qty:
                    fee = gross*self.fee
                    self.fills.append(ExitFill(t.ts_ns, qty, gross, fee))
                    self.left -= qty
                    self.total_gross += gross
                    self.total_fees += fee
                    self._record(t, "fill" if not self.left else "partial_ioc")
                    self.pending = None
                    if not self.left:
                        self.final_tick = t
                        return
                else:
                    self._record(t, "reject_no_executable_depth")
                    self.pending = None
            if self.pending is not None:
                return
        if self.reason is None:
            self.reason = self._signal(t, book, qty)
            if self.reason is None:
                return
            self.trigger = t
            self._record(t, "exit:"+self.reason)
        # Re-submit underlying intent on a new observed event after IOC/timeout.
        # This takes normal modeled latency and never consumes the same depth twice.
        self.pending = t.ts_ns
        self._record(t, "submit_exit")

    def _signal(self, t, book, fillable_qty):
        c, score, mark = self.config, t.score, self.mark
        if t.risk_flag:
            return "external_risk"
        if score is not None and c.invalid_score is not None and score <= c.invalid_score:
            return "invalid_score"
        if score is not None and c.relative_score_drop is not None:
            anchor = self.entry.score if c.relative_anchor == "entry" else self.peak_score
            if anchor-score >= c.relative_score_drop:
                return "relative_score_drop"
        if mark is not None and c.loss_limit_eur is not None and mark <= -_decimal(c.loss_limit_eur):
            return "max_loss"
        if (book is None or fillable_qty < self.left or
                (c.max_spread_bps is not None and book[1] > _decimal(c.max_spread_bps))):
            return "liquidity"
        if t.ts_ns-self.entry.ts_ns >= c.max_hold_ns:
            return "max_hold"
        if self.mode == "A":
            return "first_net_profit" if mark > _decimal(c.a_profit_margin_eur) else None
        self.peak_pnl = mark if self.peak_pnl is None else max(self.peak_pnl, mark)
        if self.peak_pnl > 0:
            if score is not None and c.b_hold_score_min is not None and score <= c.b_hold_score_min:
                return "score_neutral_or_adverse"
            if c.b_target_eur is not None and mark >= _decimal(c.b_target_eur):
                return "profit_target"
            if c.b_trailing_eur is not None and self.peak_pnl-mark >= _decimal(c.b_trailing_eur):
                return "trailing_net_pnl"
        return None

    def result(self):
        closed = not self.left
        return ExitResult(
            self.mode, self.entry,
            "closed" if closed else "open_partial" if self.fills else "pending_exit" if self.pending is not None else "open",
            self.reason, self.trigger.ts_ns if self.trigger else None,
            self.trigger.score if self.trigger else None, self.trigger.zscores if self.trigger else (),
            self.final_tick.score if self.final_tick else None, self.final_tick.zscores if self.final_tick else (),
            self.total_gross-self.basis if closed else None,
            self.total_net-self.basis-self.entry_fee if closed else None,
            self.left, self.total_net, self.mark, tuple(self.fills), tuple(self.trace),
        )


def compare_exits(entry: FrozenEntry, ticks: Iterable[ExitTick],
                  config: ExitConfig = ExitConfig()) -> dict[str, ExitResult]:
    """Same frozen entry for both policies; independent depth books thereafter.

    Each item is a received depth observation, or an explicit invalidation with
    book_valid=False. To include a score-only event, annotate its causal depth
    with its older quote_ts_ns: it can mark liquidation if fresh, never fill.
    Ignore pre-entry ticks and entry-time ties. Auditing exact
    instrument increments or order-queue risk is out of scope; no maker fills.
    Multiple calls for overlapping intents are counterfactual, not a portfolio.
    Timeout is acted on at the next observed event, not an invented book tick.
    One normalized event per timestamp is required: caller must disambiguate ties
    before replay, never by choosing the best quote.
    """
    _config(config)
    if (_decimal(entry.quantity) <= 0 or _decimal(entry.notional_eur) <= 0
            or _decimal(entry.fees_eur) < 0 or not isfinite(entry.score)
            or len(entry.zscores) != len(entry.weights)):
        raise ValueError("invalid frozen filled entry")
    pair = {p: _Replay(p, entry, config) for p in ("A", "B")}
    previous = None
    for t in ticks:
        if previous is not None and t.ts_ns <= previous:
            raise ValueError("depth ticks must be strictly chronological")
        previous = t.ts_ns
        if t.ts_ns <= entry.ts_ns:
            continue
        if t.score is not None and not isfinite(t.score):
            raise ValueError("nonfinite score")
        book = _book(t, config)
        for state in pair.values():
            state.step(t, book)
        if not any(s.left for s in pair.values()):
            break
    return {p: s.result() for p, s in pair.items()}
