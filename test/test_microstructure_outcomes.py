import pytest

from research.microstructure.features import Book
from research.microstructure.outcomes import BookEvent, BookTimeline, walk_taker

S = 10**9


def book(mid):
    return Book(((mid - 1., 1.),), ((mid + 1., 1.), (mid + 2., 2.)))


def test_mid_labels_use_latest_known_not_next_and_never_cross_gap():
    t = BookTimeline([BookEvent(0, "a", book(100)), BookEvent(2*S, "a", book(101)),
                      BookEvent(3*S, "b", book(200))])
    assert t.returns(0, max_age_ns=S, horizons=(1, 2, 3, 5)) == {
        1: 0., 2: pytest.approx(.01), 3: None, 5: None}
    assert t.returns(0, max_age_ns=0, horizons=(1,)) == {1: None}
    with pytest.raises(ValueError):
        BookTimeline([BookEvent(1, "a", book(100)), BookEvent(0, "b", book(100))])


def test_depth_walk_charges_commissions_on_notional_not_twice_for_spread():
    kwargs = dict(side="buy", quantity=2, commission=.008, slippage=0.)
    fill = walk_taker(book(100), **kwargs)
    assert fill.average_price == 101.5
    assert fill.commission == pytest.approx(203*.008)
    assert walk_taker(book(100), **kwargs, spread_multiplier=2).average_price == 103
    assert walk_taker(book(100), **(kwargs | {"quantity": 4})) is None
