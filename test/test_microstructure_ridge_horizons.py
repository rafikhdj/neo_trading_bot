import numpy as np
import pandas as pd

from research.microstructure.ridge_experiment import FEATURES, US, build
from research.microstructure.ridge_horizon_cv import HORIZONS, evaluate, features_on_common_grid


def test_same_known_features_different_realized_horizon():
    day = "2026-01-01"
    start = pd.Timestamp(day, tz="UTC").value // 1000
    seconds = np.arange(600)
    q = pd.DataFrame(dict(local_timestamp=start + seconds*US, bid_price=100+seconds*.01,
                          ask_price=102+seconds*.01, bid_amount=3., ask_amount=1.))
    t = pd.DataFrame(dict(local_timestamp=[start + 23*US], side=["sell"], amount=[1.], price=[100.]))
    frames, counts = features_on_common_grid(q, t, day)
    assert set(counts) == set(HORIZONS)
    assert len(frames[1]) == len(frames[300]) > 0
    assert list(frames[1].index) == list(frames[300].index)
    assert frames[1].loc[:, FEATURES].equals(frames[300].loc[:, FEATURES])
    assert (frames[1].target_bps < frames[300].target_bps).all()
    assert len(build(q, t, start, horizon_seconds=1)) > len(frames[1])


def test_cv_uses_previous_dates_only_and_excludes_aug_dec_pilot():
    x = pd.DataFrame(np.ones((100, len(FEATURES))), columns=FEATURES)
    x["target_bps"] = np.arange(100)
    frames = {d: {h: x for h in HORIZONS} for d in (
        "2026-04-01", "2026-01-01", "2026-02-01", "2026-03-01", "2026-12-01")}
    report, dates = evaluate(frames)
    assert dates == ["2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01"]
    assert report[30]["by_test_day"]["2026-04-01"]["training_dates"] == dates[:3]
    assert report[5]["pooled"]["n"] == 100
