from dataclasses import replace
from decimal import Decimal as D

import pytest

from research.dqt.entry import EntryConfig, EntryObservation, replay_entry
from research.dqt.execution import ExitConfig, ExitTick, compare_exits

C = EntryConfig(slippage_bps=0, latency_ns=1, max_wait_ns=2,
                max_spread_bps=None, quantity_step=.0001)


def event(ts, score, *, ask=100., size=2., second=(), eligible=True, quote_ts=None, valid=True):
    return EntryObservation(ExitTick(ts, ((ask-1, 2.),), ((ask, size), *second),
                                     score, (.5, .2), valid, quote_ts_ns=quote_ts),
                            eligible, (1., 1.))


def actions(result):
    return [x.action for x in result.trace]


def test_crossing_not_level_and_unknown_breaks_crossing():
    result = replay_entry([event(1, 2), event(2, 2.5), event(3, None),
                           event(4, 3), event(5, 1), event(6, 2), event(7, 2)], C)
    assert result.signal.ts_ns == 6 and result.entry.ts_ns == 7
    assert actions(result).count("crossing") == 1
    assert result.entry.score == 2 and result.fill_observation.tick.ts_ns == 7


def test_pending_on_signal_and_never_uses_signal_quote_even_with_zero_latency():
    c = replace(C, latency_ns=0)
    r = replay_entry([event(1, 0), event(2, 2, ask=50)], c)
    assert r.status == "pending" and r.entry is None
    r = replay_entry([event(1, 0), event(2, 2, ask=50), event(3, 5, ask=100)], c)
    assert r.entry.ts_ns == 3 and r.entry.quantity < D(1)
    assert r.entry.score == 2 and r.fill_observation.tick.score == 5


def test_fee_slippage_and_multilevel_partial_ioc_cancel_remainder():
    c = replace(C, slippage_bps=10)
    r = replay_entry([event(1, 0), event(2, 2),
                      event(3, 3, size=.3, second=((102., .2),))], c)
    assert r.status == "long" and r.entry.quantity == D(".5")
    assert r.entry.notional_eur == D("50.4504")
    assert r.entry.fees_eur == D("0.4036032")
    assert r.spent_eur == D("50.8540032") and r.unspent_eur == D("49.1459968")
    assert "cancel_ioc_remainder" in actions(r)


def test_quote_budget_is_inclusive_of_fees_and_currency_rounding():
    r = replay_entry([event(1, 0), event(2, 2), event(3, 2)], C)
    assert r.entry.quantity == D(".9920")
    assert r.spent_eur == D("99.99360")
    assert r.unspent_eur == D(".00640")


def test_no_entry_when_old_depth_only_after_latency_or_timeout():
    r = replay_entry([event(1, 0), event(2, 2),
                      event(3, 2, quote_ts=2), event(6, 2), event(7, 2)], C)
    assert r.entry is None and r.status == "cancelled"
    assert actions(r) == ["crossing", "submit_entry", "cancel_timeout"]


def test_pending_gate_cancels_without_retry_while_score_high():
    r = replay_entry([event(1, 0), event(2, 2), event(3, 2, eligible=False),
                      event(4, 2)], C)
    assert r.status == "cancelled" and r.entry is None
    assert actions(r)[-1] == "cancel_risk_or_cost"


def test_rejection_minimum_then_distinct_crossing_can_act():
    c = replace(C, minimum_quantity=.5)
    r = replay_entry([event(1, 0), event(2, 2), event(3, 2, size=.2),
                      event(4, 2), event(5, 0), event(6, 2), event(7, 2)], c)
    assert actions(r).count("crossing") == 2
    assert "reject_minimum" in actions(r) and r.entry.ts_ns == 7


def test_stale_book_and_bad_chronology_are_not_fillable():
    c = replace(C, max_quote_age_ns=1)
    r = replay_entry([event(1, 0), event(4, 2, quote_ts=1)], c)
    assert r.status == "rejected" and actions(r)[-1] == "reject_signal_book"
    with pytest.raises(ValueError, match="strictly chronological"):
        replay_entry([event(1, 0), event(1, 2)], C)
    with pytest.raises(ValueError, match="future quote"):
        replay_entry([event(1, 0), event(2, 2, quote_ts=3)], C)


def test_synthetic_same_frozen_entry_flows_to_both_policies():
    r = replay_entry([event(1, 0), event(2, 2), event(3, 2, size=.5)], C)
    c = ExitConfig(slippage_bps=0, latency_ns=1,
                   max_spread_bps=None, b_target_eur=3)
    x = compare_exits(r.entry, [event(t, 2, ask=p+1).tick
                              for t,p in [(4,102),(5,103),(6,108),(7,109)]], c)
    assert x["A"].entry is x["B"].entry is r.entry
    assert x["A"].pnl_net_eur == D("0.688")
    assert x["B"].pnl_net_eur == D("3.664")
    assert x["A"].reason == "first_net_profit" and x["B"].reason == "profit_target"
