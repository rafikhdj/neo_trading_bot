import numpy as np
import pandas as pd

from research.microstructure.ridge_experiment import FEATURES, US, build, fit_predict, summarize


def streams():
    seconds = np.arange(121)
    quotes = pd.DataFrame(dict(local_timestamp=seconds * US, bid_price=100.,
                               ask_price=102., bid_amount=3., ask_amount=1.))
    trades = pd.DataFrame(dict(local_timestamp=[23*US, 30*US], side=["sell", "buy"],
                               amount=[1., 10.], price=[100., 100.]))
    return quotes, trades


def test_future_quotes_change_target_only():
    q, tr = streams()
    original = build(q, tr, 0).iloc[0]
    q.loc[q.local_timestamp >= 30*US, ["bid_price", "ask_price"]] += 1
    modified = build(q, tr, 0).iloc[0]
    assert original.t_us == 30*US
    assert original.tfi_10s == -1
    assert original.obi_bbo == .5
    np.testing.assert_array_equal(original[list(FEATURES)], modified[list(FEATURES)])
    assert original.target_bps == 0 < modified.target_bps


def test_reject_gap_and_ignore_invalid_quote_not_just_drop():
    q, tr = streams()
    assert 30*US in set(build(q, tr, 0).t_us)
    assert 30*US not in set(build(q[~q.local_timestamp.between(37*US, 51*US)], tr, 0).t_us)
    q.loc[q.local_timestamp == 38*US, "ask_amount"] = np.nan
    assert 30*US not in set(build(q, tr, 0).t_us)


def test_model_never_reads_test_target():
    rng = np.random.default_rng(42)
    train = pd.DataFrame(rng.normal(size=(500, len(FEATURES))), columns=FEATURES)
    train["target_bps"] = 2*train[FEATURES[0]]
    test = train.iloc[-40:].copy()
    predicted = fit_predict(train.iloc[:-40], test)
    assert summarize(test.target_bps.to_numpy(), predicted, np.zeros(len(test)))["oos_r2_vs_zero"] > .99
    test["target_bps"] = -100.
    np.testing.assert_array_equal(predicted, fit_predict(train.iloc[:-40], test))
