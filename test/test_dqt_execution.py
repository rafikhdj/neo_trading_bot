from dataclasses import replace
from decimal import Decimal as D

import pytest

from research.dqt.execution import ExitConfig, ExitTick, FrozenEntry, compare_exits


ENTRY = FrozenEntry(0, 1, 100, .8, 2., (.5, .2), (1., 1.))
BASE = ExitConfig(slippage_bps=0, latency_ns=1, max_wait_ns=2,
                  max_hold_ns=30, loss_limit_eur=None, max_spread_bps=None)


def tick(t, bid, score=2., size=1, extra=(), **kw):
    return ExitTick(t, ((bid, size), *extra), ((bid+1, 1),), score,
                    (.5, .1), **kw)


def test_policies_get_same_realized_entry_and_disagree_at_first_profitable_mark():
    a, b = compare_exits(ENTRY, [tick(1, 102), tick(2, 102), tick(3, 104),
                                tick(4, 107), tick(5, 108)], BASE).values()
    assert a.entry is b.entry is ENTRY
    assert (a.reason, a.trigger_ts_ns, a.fills[0].ts_ns) == ("first_net_profit", 1, 2)
    assert a.pnl_net_eur == D("0.384")
    assert (b.reason, b.trigger_ts_ns, b.fills[0].ts_ns) == ("profit_target", 4, 5)
    assert b.pnl_net_eur == D("6.336")
    assert b.score_at_final_fill == 2.


def test_zero_is_not_profit_and_margin_can_prevent_an_exit():
    e = replace(ENTRY, fees_eur=0)
    cfg = replace(BASE, fee=0, a_profit_margin_eur=1, b_target_eur=None)
    a = compare_exits(e, [tick(1, 100), tick(2, 101), tick(3, 102), tick(4, 102)], cfg)["A"]
    assert a.trigger_ts_ns == 3
    assert a.pnl_net_eur == D("2")
    cfg = replace(cfg, a_profit_margin_eur=0)
    a = compare_exits(e, [tick(1, 100), tick(2, 101), tick(3, 101)], cfg)["A"]
    assert a.trigger_ts_ns == 2


def test_latency_can_erase_positive_pnl_and_bids_already_include_spread():
    cfg = replace(BASE, latency_ns=2, slippage_bps=10)
    r = compare_exits(ENTRY, [tick(1, 103), tick(2, 105), tick(3, 100)], cfg)["A"]
    assert r.trigger_ts_ns == 1
    assert r.fills[0].ts_ns == 3
    assert r.fills[0].gross_proceeds_eur == D("99.9")
    assert r.pnl_net_eur == D("-1.6992")


def test_multi_level_walk_and_common_liquidity_partial_and_retry_no_double_fill():
    cfg = replace(BASE, fee=0)
    events = [tick(1, 101, size=.25), tick(2, 102, size=.4, extra=((101, .2),)),
              tick(3, 100, size=.3), tick(4, 100, size=.3)]
    result = compare_exits(ENTRY, events, cfg)
    for r in result.values():
        assert r.reason == "liquidity"
        assert [x.quantity for x in r.fills] == [D(".6"), D(".3"), D(".1")]
        assert [x.ts_ns for x in r.fills] == [2,3,4]
        assert r.fills[0].gross_proceeds_eur == D("61.0")
        assert r.pnl_gross_eur == 1


def test_incomplete_exit_does_not_invent_full_round_trip_pnl():
    r = compare_exits(ENTRY, [tick(1, 101, size=.25), tick(2, 102, size=.2)], BASE)["B"]
    assert r.status == "open_partial"
    assert r.open_quantity == D(".8")
    assert r.pnl_gross_eur is r.pnl_net_eur is None
    assert [t.action for t in r.trace if t.action!="mark"] == [
        "exit:liquidity", "submit_exit", "partial_ioc", "submit_exit",
    ]


def test_timeout_and_invalid_quote_cannot_fill():
    cfg = replace(BASE, latency_ns=2, max_wait_ns=1)
    events = [tick(1, 102), tick(5, 150), tick(7, 150, book_valid=False),
              tick(9, 100)]
    a = compare_exits(ENTRY, events, cfg)["A"]
    assert [f.ts_ns for f in a.fills] == [9]
    assert "cancel_timeout" in [x.action for x in a.trace]
    assert "reject_no_executable_depth" in [x.action for x in a.trace]


def test_b_trailing_peak_and_real_score_while_in_position():
    cfg = replace(BASE, fee=0, b_target_eur=None, b_trailing_eur=1)
    b = compare_exits(ENTRY, [tick(1, 101), tick(2, 104), tick(3, 103), tick(4, 102)], cfg)["B"]
    assert b.reason == "trailing_net_pnl"
    assert b.trigger_ts_ns == 3
    b = compare_exits(ENTRY, [tick(1, 101), tick(2, 101, 0), tick(3, 101)], cfg)["B"]
    assert b.reason == "score_neutral_or_adverse"
    assert b.score_at_trigger == 0


def test_relative_anchor_is_distinct_from_absolute_threshold_and_max_hold():
    cfg = replace(BASE, relative_score_drop=1., relative_anchor="peak")
    events = [tick(1, 100, 4), tick(2, 100, 2.9), tick(3, 100)]
    assert compare_exits(ENTRY, events, cfg)["A"].reason == "relative_score_drop"
    e = [*events, tick(31, 100), tick(32, 100)]
    assert compare_exits(ENTRY, e, replace(cfg, relative_anchor="entry"))["A"].reason == "max_hold"
    absolute = [tick(1, 110, -1), tick(2, 100)]
    assert compare_exits(ENTRY, absolute, cfg)["A"].reason == "invalid_score"


def test_invalid_order_of_ticks_and_entry_quantities_fail_closed():
    with pytest.raises(ValueError, match="strictly chronological"):
        compare_exits(ENTRY, [tick(1, 100), tick(1, 100)], BASE)
    with pytest.raises(ValueError, match="invalid frozen"):
        compare_exits(replace(ENTRY, quantity=0), [tick(1, 100)], BASE)


def test_score_only_events_cannot_fill_and_quotes_expire():
    cfg = replace(BASE, max_quote_age_ns=2)
    a = compare_exits(ENTRY, [tick(1, 102),
                              tick(2, 102, quote_ts_ns=1),
                              tick(3, 100)], cfg)["A"]
    assert a.fills[0].ts_ns == 3 and a.pnl_net_eur < 0
    a = compare_exits(ENTRY, [tick(1, 100),
                              tick(4, 100, quote_ts_ns=1),
                              tick(5, 100)], cfg)["A"]
    assert a.reason == "liquidity" and a.trigger_ts_ns == 4
