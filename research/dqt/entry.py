"""Offline transition from CASH to a single frozen, taker-funded LONG.

Consumes a frozen chronological signal stream and real (or test-fixture)
depth observations. No venue, queues, maker assumptions, or trading calls.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal as D, ROUND_DOWN, localcontext
from math import isfinite
from typing import Iterable

from .execution import ExitTick, FrozenEntry, _book, _decimal

ZERO = D(0)


@dataclass(frozen=True)
class EntryObservation:
    tick: ExitTick
    eligible: bool = True
    weights: tuple[float, ...] = ()


@dataclass(frozen=True)
class EntryConfig:
    budget_eur: float = 100.
    score_threshold: float = 1.
    fee: float = .008
    slippage_bps: float = 10.
    latency_ns: int = 1_000_000_000
    max_wait_ns: int = 5_000_000_000
    max_quote_age_ns: int = 2_000_000_000
    max_spread_bps: float | None = 25.
    minimum_quantity: float = 0.
    minimum_notional_eur: float = 0.
    quantity_step: float | None = None


@dataclass(frozen=True)
class EntryIntent:
    ts_ns: int
    score: float
    zscores: tuple[float, ...]
    weights: tuple[float, ...]


@dataclass(frozen=True)
class EntryTransition:
    ts_ns: int
    action: str
    detail: str


@dataclass(frozen=True)
class EntryResult:
    status: str
    entry: FrozenEntry | None
    signal: EntryIntent | None
    spent_eur: D
    unspent_eur: D
    trace: tuple[EntryTransition, ...]
    fill_observation: EntryObservation | None = None


def _config(c):
    if (_decimal(c.budget_eur) <= 0 or not 0 <= _decimal(c.fee) < 1
            or not 0 <= _decimal(c.slippage_bps) < 10000 or not isfinite(c.score_threshold)):
        raise ValueError("invalid budget, score threshold or taker costs")
    if min(c.latency_ns, c.max_wait_ns, c.max_quote_age_ns) < 0:
        raise ValueError("negative latency, wait or quote age")
    for x in (c.max_spread_bps, c.minimum_quantity, c.minimum_notional_eur):
        if x is not None and _decimal(x) < 0:
            raise ValueError("negative spread or instrument minimum")
    if c.quantity_step is not None and _decimal(c.quantity_step) <= 0:
        raise ValueError("quantity step must be positive")


def _ask_walk(asks, config):
    """Quote-currency budget includes commission and adverse slippage."""
    fee = _decimal(config.fee)
    slip = _decimal(config.slippage_bps)/10000
    left = _decimal(config.budget_eur)
    step = _decimal(config.quantity_step) if config.quantity_step is not None else None
    qty = gross = commission = ZERO
    levels = 0
    with localcontext() as ctx:
        ctx.prec = 40
        ctx.rounding = ROUND_DOWN
        for p, q in asks:
            px, size = _decimal(p)*(1+slip), _decimal(q)
            unit = px*(1+fee)
            take = min(size, left/unit)
            if step is not None:
                take = (take/step).to_integral_value(rounding=ROUND_DOWN)*step
            if take > 0:
                traded = take*px
                charged = traded*fee
                left -= traded+charged
                qty += take
                gross += traded
                commission += charged
                levels += 1
            # A marketable ask is never cheaper at a later level.
            if left <= 0 or (step is not None and left < step*unit):
                break
    return qty, gross, commission, left, levels


def replay_entry(ticks: Iterable[EntryObservation],
                 config: EntryConfig = EntryConfig()) -> EntryResult:
    """One crossing, one pending modeled intent, optional filled LONG.

    An initial observation above the threshold is not a crossing. Unknown
    score breaks the continuity required for a crossing. Signals arriving
    while pending are not queued. An external risk/cost flag can block a
    signal or cancel its intent before the simulated IOC arrives. On arrival
    a fresh observed quote is used once, never a score-only event or the
    decision quote. Any unspent IOC budget is cancelled. Entry quantities and
    costs are Decimal in the returned frozen entry.
    """
    _config(config)
    deadline_after = config.latency_ns+config.max_wait_ns
    balance = _decimal(config.budget_eur)
    history = []
    previous_time = prior_score = None
    pending = last_signal = None
    last_status = "no_signal"

    def record(t, name, why):
        history.append(EntryTransition(t.ts_ns, name, why))

    for obs in ticks:
        t = obs.tick
        if previous_time is not None and t.ts_ns <= previous_time:
            raise ValueError("entry observations must be strictly chronological")
        previous_time = t.ts_ns
        if t.quote_ts_ns is not None and t.quote_ts_ns > t.ts_ns:
            raise ValueError("future quote")
        if t.score is not None and not isfinite(t.score):
            raise ValueError("nonfinite score")
        if len(t.zscores) != len(obs.weights):
            raise ValueError("score provenance has mismatched weights")
        cross = (prior_score is not None and t.score is not None
                 and prior_score <= config.score_threshold < t.score)
        prior_score = t.score

        if pending is not None:
            elapsed = t.ts_ns-pending.ts_ns
            if elapsed > deadline_after:
                record(t, "cancel_timeout", "entry IOC not executed by deadline")
                last_status, pending = "cancelled", None
                continue
            if t.risk_flag or not obs.eligible:
                record(t, "cancel_risk_or_cost", "external eligibility invalidated")
                last_status, pending = "cancelled", None
                continue
            if (not elapsed or elapsed < config.latency_ns
                    or t.quote_ts_ns not in (None, t.ts_ns)):
                continue
            b = _book(t, config)
            if b is None or (config.max_spread_bps is not None and b[1] > _decimal(config.max_spread_bps)):
                record(t, "reject_execution_book", "missing/invalid depth or excessive spread at IOC")
                last_status, pending = "rejected", None
                continue
            qty, gross, fee, rest, levels = _ask_walk(t.asks, config)
            if (qty <= 0 or qty < _decimal(config.minimum_quantity)
                    or gross < _decimal(config.minimum_notional_eur)):
                record(t, "reject_minimum", "displayed affordable qty/notional insufficient")
                last_status, pending = "rejected", None
                continue
            # The replay retains the same causal score/weights used to decide
            # the entry. Execution-time signal is separately observable in t.
            entered = FrozenEntry(t.ts_ns, qty, gross, fee, pending.score,
                                  pending.zscores, pending.weights)
            record(t, "fill_entry", f"{qty} base units across {levels} levels")
            if rest > D("0.00000001"):
                record(t, "cancel_ioc_remainder", f"{rest} EUR unspent")
            return EntryResult("long", entered, pending, gross+fee, rest, tuple(history), obs)

        if not cross:
            continue
        last_signal = EntryIntent(t.ts_ns, t.score, t.zscores, obs.weights)
        record(t, "crossing", "previous defined score at/below threshold; current above")
        if t.risk_flag or not obs.eligible:
            record(t, "reject_risk_or_cost", "external gate does not allow entry")
            last_status = "rejected"
            continue
        b = _book(t, config)
        if b is None or (config.max_spread_bps is not None and b[1] > _decimal(config.max_spread_bps)):
            record(t, "reject_signal_book", "missing/invalid depth or excessive spread at signal")
            last_status = "rejected"
            continue
        pending = last_signal
        record(t, "submit_entry", "pending modeled taker IOC")

    if pending is not None:
        return EntryResult("pending", None, pending, ZERO, balance, tuple(history))
    return EntryResult(last_status, None, last_signal, ZERO, balance, tuple(history))
