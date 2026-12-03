import math

import pytest

from research.microstructure.features import (
    Book, TradeFlow, absorption, quote_flow, realized_volatility, trade_flow,
)


def test_mid_spread_depth_obi_microprice():
    b = Book(((99., 3.), (98., 2.)), ((101., 1.), (102., 4.)))
    assert b.mid == 100
    assert b.spread == 2 and b.relative_spread == .02
    assert b.microprice == 100.5
    assert b.imbalance() == .5 and b.imbalance(2) == 0
    with pytest.raises(ValueError):
        b.imbalance(5)
    with pytest.raises(ValueError):
        Book(((101., 1.),), ((101., 1.),))


def test_quote_flow_distinguishes_price_and_size():
    a = Book(((99., 3.),), ((101., 1.),))
    b = Book(((100., 2.),), ((101., 4.),))
    f = quote_flow(a, b)
    assert (f.bid_added, f.bid_removed, f.ask_added, f.ask_removed) == (2, 0, 3, 0)
    assert (f.bid_price_changed, f.ask_price_changed, f.ofi) == (True, False, -1)
    assert quote_flow(b, a).ofi == 1


def test_tfi_uses_notional_and_never_guesses_side():
    f = trade_flow([("buy", 10., 3.), ("sell", 20., 3.5)])
    assert f.notional == 100 and f.tfi == -.4 and f.count == 2
    assert trade_flow([]).tfi is None
    with pytest.raises(ValueError):
        trade_flow([("unknown", 1., 1.)])


def test_realized_volatility():
    assert realized_volatility([100, 110, 110]) == pytest.approx(math.log(1.1))


def test_absorption_controls_and_missing_not_false():
    cases = (
        (97.5, TradeFlow(30, 70, 2), (True, True, True)),
        (97.5, TradeFlow(50, 50, 2), (False, True, False)),
        (97., TradeFlow(30, 70, 2), (False, False, True)),
    )
    for mid, flow, expected in cases:
        args = dict(mid_35m=100., mid_5m=97.5,
                    book=Book(((mid-.01, 3.),), ((mid+.01, 1.),)),
                    flow=flow, prior_notionals=(50.,) * 24)
        assert tuple(absorption(**args, complete=True).values()) == expected
        with pytest.raises(ValueError):
            absorption(**args, complete=False)
