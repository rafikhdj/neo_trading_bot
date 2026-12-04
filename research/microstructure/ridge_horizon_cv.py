"""Chronological multi-horizon Ridge diagnostic, with common decision timestamps."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

from .ridge_experiment import FEATURES, QUOTE_FIELDS, build, fit_predict, summarize

HORIZONS = (1, 5, 10, 30, 60, 120, 300)
MIN_ROWS = 100
MIN_TRAIN_DAYS = 3
REFERENCE_SECONDS = 30
# Frozen before download. This was not the Aug-Dec exploratory sample.
FRESH_SAMPLE_LAST = "2026-07-01"


def verified_md5(path: Path):
    headers = path.with_name(path.name + ".headers").read_text()
    ref = re.findall(r'^(?:x-md5|x-amz-meta-md5|etag):\s*"?([a-f0-9]{32})"?\s*$',
                     headers, flags=re.MULTILINE | re.IGNORECASE)
    with path.open("rb") as f:
        if hashlib.file_digest(f, "md5").hexdigest() not in ref:
            raise ValueError(f"{path.name}: provider integrity unverified")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_pair(qpath, tpath, day):
    q = pd.read_csv(qpath, usecols=list(QUOTE_FIELDS) + ["symbol"])
    tr = pd.read_csv(tpath, usecols=["symbol", "local_timestamp", "side", "price", "amount", "id"])
    symbol = "XBT/EUR" if day < "2026-07-10" else "BTC/EUR"
    if set(q.symbol.unique()) != {symbol} or set(tr.symbol.unique()) != {symbol}:
        raise ValueError(f"{day}: expected {symbol}")
    dupe = tr[tr.id.notna() & tr.id.duplicated(keep=False)]
    if len(dupe) and dupe.groupby("id")[["side", "price", "amount"]].nunique().gt(1).any().any():
        raise ValueError(f"{day}: conflicting trade id")
    return q, tr.loc[tr.id.isna() | ~tr.id.duplicated(keep="first")]


def features_on_common_grid(q, tr, day):
    start = pd.Timestamp(day, tz="UTC").value // 1000
    frames = {h: build(q, tr, start, horizon_seconds=h).set_index("t_us") for h in HORIZONS}
    common = frames[REFERENCE_SECONDS].index
    for frame in frames.values():
        common = common.intersection(frame.index, sort=False)
    results = {h: frame.loc[common] for h, frame in frames.items()}
    for h in HORIZONS:
        if not results[h].loc[:, FEATURES].equals(results[REFERENCE_SECONDS].loc[:, FEATURES]):
            raise ValueError(f"{day}: lookahead or differing feature definitions across horizons")
    return results, {h: len(frame) for h, frame in frames.items()}


def evaluate(frames):
    dates = sorted(d for d, z in frames.items()
                   if d <= FRESH_SAMPLE_LAST and len(z[REFERENCE_SECONDS]) >= MIN_ROWS)
    reports = {}
    for h in HORIZONS:
        per_day, pooled = {}, []
        for i, d in enumerate(dates[MIN_TRAIN_DAYS:], MIN_TRAIN_DAYS):
            train_dates = dates[:i]
            train = pd.concat([frames[x][h] for x in train_dates])
            test = frames[d][h]
            p = fit_predict(train, test)
            y = test.target_bps.to_numpy()
            baseline = np.full(len(test), train.target_bps.mean())
            per_day[d] = {"training_dates": train_dates, **summarize(y, p, baseline)}
            pooled.append((y, p, baseline))
        reports[h] = {"by_test_day": per_day,
                      "pooled": summarize(*(np.concatenate(v) for v in zip(*pooled))) if pooled else None}
    return reports, dates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    frames, sources = {}, {}
    for qpath in sorted(args.data.glob("*-quotes.csv.gz")):
        day = qpath.name[:10]
        if day > FRESH_SAMPLE_LAST:
            continue
        tpath = args.data / f"{day}-trades.csv.gz"
        if not tpath.exists():
            continue
        q_sha, t_sha = verified_md5(qpath), verified_md5(tpath)
        q, tr = read_pair(qpath, tpath, day)
        frames[day], widths = features_on_common_grid(q, tr, day)
        sources[day] = {"quote_sha256": q_sha, "trade_sha256": t_sha, "quotes": len(q), "trades": len(tr),
                        "eligible_by_horizon": widths, "common_windows": len(frames[day][REFERENCE_SECONDS])}
    reports, dates = evaluate(frames)
    out = {"asset": "BTC/EUR", "vendor": "Tardis Kraken first UTC day of month",
           "parameters": {"horizons_seconds": HORIZONS, "decision_grid_seconds": 30, "alpha": 10.,
                          "min_training_dates": MIN_TRAIN_DAYS, "min_common_rows_per_day": MIN_ROWS,
                          "features": FEATURES, "previous_aug_dec_pilot_excluded": True},
           "notice": "Retrospective chronological CV, not an untouched final test after horizon selection. "
                     "Several labels share future returns at horizons over 30 s; observations are not independent. "
                     "CSV do not include every disconnection marker. No trading simulation.",
           "input_dates": dates, "sources": sources, "cross_validation": reports}
    args.report.write_text(json.dumps(out, indent=2, allow_nan=False) + "\n")
    print(json.dumps({h: z["pooled"] for h,z in reports.items()}, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
