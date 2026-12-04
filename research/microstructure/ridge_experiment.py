"""Public BTC/EUR L1 and signed trades research; this script never places orders."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

US = 1_000_000
H = 30 * US
LOOKBACK = 10 * US
MAX_STALE = 2 * US
MAX_QUOTE_GAP = 10 * US
FEATURES = ("ofi_normalized_10s", "obi_bbo", "microprice_gap_bps", "tfi_10s", "log1p_trade_count_10s")
QUOTE_FIELDS = ("local_timestamp", "bid_price", "ask_price", "bid_amount", "ask_amount")


def build(quotes: pd.DataFrame, trades: pd.DataFrame, day_start: int, *,
          horizon_seconds: int = 30) -> pd.DataFrame:
    """Features use reception strictly before t; target is the state before t+h."""
    if type(horizon_seconds) is not int or not 1 <= horizon_seconds <= 3600:
        raise ValueError("Invalid prediction horizon")
    horizon_us = horizon_seconds * US
    q = quotes.loc[:, QUOTE_FIELDS]
    if q.local_timestamp.isna().any() or trades.local_timestamp.isna().any():
        raise ValueError("Missing receipt timestamp")
    if not q.local_timestamp.is_monotonic_increasing or not trades.local_timestamp.is_monotonic_increasing:
        raise ValueError("Nonmonotonic vendor reception timestamps")
    valid_q = (np.isfinite(q.loc[:, QUOTE_FIELDS[1:]]).all(axis=1)
               & (q.bid_price > 0) & (q.ask_price > q.bid_price)
               & (q.bid_amount > 0) & (q.ask_amount > 0))
    # Index bad quote records separately so a noisy window is rejected, not stitched.
    bad_ts = q.local_timestamp[~valid_q].to_numpy(dtype=np.int64)
    q = q.loc[valid_q]
    if len(q) < 2:
        raise ValueError("Insufficient valid quotes")
    ts = q.local_timestamp.to_numpy(dtype=np.int64)
    tp = trades.local_timestamp.to_numpy(dtype=np.int64)
    if ts[0] < day_start or ts[-1] >= day_start + 86400 * US or (
        len(tp) and (tp[0] < day_start or tp[-1] >= day_start + 86400 * US)
    ):
        raise ValueError("Input date differs from receipt-time UTC day")
    bp, ap, bq, aq = (q[c].to_numpy(dtype=float) for c in QUOTE_FIELDS[1:])
    mid = (bp + ap) / 2
    # Signed changes at unchanged prices; new level added on improvement,
    # old level removed on deterioration. Units are base currency.
    signed = (np.where(bp[1:] >= bp[:-1], bq[1:], 0) - np.where(bp[1:] <= bp[:-1], bq[:-1], 0)
              - np.where(ap[1:] <= ap[:-1], aq[1:], 0) + np.where(ap[1:] >= ap[:-1], aq[:-1], 0))
    ofi = np.r_[0., np.cumsum(signed)]
    gaps = np.r_[0, np.cumsum(np.diff(ts) > MAX_QUOTE_GAP)]
    now = np.arange(day_start + H, day_start + 86400 * US - horizon_us, H, dtype=np.int64)
    start, at, end = [np.searchsorted(ts, x, side="left") - 1
                      for x in (now - LOOKBACK, now, now + horizon_us)]
    ok = (start >= 0) & (end >= 0) & (at >= 0)
    ok &= ((now - LOOKBACK - ts[start]) <= MAX_STALE) & ((now - ts[at]) <= MAX_STALE)
    ok &= ((now + horizon_us - ts[end]) <= MAX_STALE) & (gaps[end] == gaps[start])
    ok &= np.searchsorted(bad_ts, now - LOOKBACK) == np.searchsorted(bad_ts, now + horizon_us)
    now, start, at, end = (x[ok] for x in (now, start, at, end))
    amount = trades.amount.to_numpy(dtype=float) * trades.price.to_numpy(dtype=float)
    side = trades.side.to_numpy()
    bad = (~np.isfinite(amount)) | (amount <= 0) | (~np.isin(side, ["buy", "sell"]))
    amount = np.where(bad, 0, amount)
    hi, lo = (np.searchsorted(tp, x, side="left") for x in (now, now - LOOKBACK))
    def total(x):
        cs = np.r_[0, np.cumsum(x)]
        return cs[hi] - cs[lo]
    flow = total(np.where(side == "buy", amount, -amount))
    gross = total(amount)
    ok_trades = total(bad) == 0
    depth = bq[at] + aq[at]
    result = pd.DataFrame({
        "t_us": now,
        "ofi_normalized_10s": (ofi[at] - ofi[start]) / ((depth + bq[start] + aq[start]) / 2),
        "obi_bbo": (bq[at] - aq[at]) / depth,
        "microprice_gap_bps": ((ap[at]*bq[at] + bp[at]*aq[at]) / depth - mid[at]) / mid[at] * 1e4,
        "tfi_10s": np.divide(flow, gross, out=np.zeros_like(flow), where=gross > 1e-12),
        "log1p_trade_count_10s": np.log1p(hi - lo),
        "target_bps": (mid[end] / mid[at] - 1) * 1e4,
    })
    return result.loc[ok_trades].reset_index(drop=True)


def fit_predict(train, test, alpha=10.):
    x, y = train.loc[:, FEATURES].to_numpy(), train.target_bps.to_numpy()
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale == 0] = 1
    x = (x - center) / scale
    slopes = np.linalg.solve(x.T @ x + alpha * np.eye(x.shape[1]), x.T @ (y - y.mean()))
    return (test.loc[:, FEATURES].to_numpy() - center) / scale @ slopes + y.mean()


def summarize(y, prediction, unconditional):
    y0 = np.mean(y*y)
    mse = np.mean((y-prediction)**2)
    trend = y != 0
    # Round-trip commission and extra slippage only, before spread; optimistic floor.
    floor = ((1 + .008) * (1 + .001) / ((1 - .008) * (1 - .001)) - 1) * 1e4
    return dict(n=len(y), rmse_bps=float(np.sqrt(mse)), zero_rmse_bps=float(np.sqrt(y0)),
                mean_baseline_rmse_bps=float(np.sqrt(np.mean((y-unconditional)**2))),
                oos_r2_vs_zero=float(1-mse/y0) if y0 else None,
                moving_sign_accuracy=float(np.mean(np.sign(y[trend]) == np.sign(prediction[trend]))) if trend.any() else None,
                mean_target_bps=float(np.mean(y)), p99_prediction_bps=float(np.quantile(prediction,.99)),
                max_prediction_bps=float(np.max(prediction)), positive_predictions_over_cost_floor=int((prediction > floor).sum()),
                cost_floor_bps=float(floor))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    frames, sources = {}, {}
    for qpath in sorted(args.data.glob("*-quotes.csv.gz")):
        day = qpath.name[:10]
        tpath = args.data / f"{day}-trades.csv.gz"
        if not tpath.exists():
            continue
        def fingerprint(path):
            with path.open("rb") as f:
                return hashlib.file_digest(f, "sha256").hexdigest()
        q = pd.read_csv(qpath, usecols=list(QUOTE_FIELDS) + ["symbol"])
        tr = pd.read_csv(tpath, usecols=["symbol", "local_timestamp", "side", "price", "amount", "id"])
        if set(q.symbol.unique()) != {"BTC/EUR"} or set(tr.symbol.unique()) != {"BTC/EUR"}:
            raise ValueError(f"{day}: expected BTC/EUR in both files")
        # Remove duplicate trade ids only when the corresponding observations agree.
        dupe = tr[tr.id.notna() & tr.id.duplicated(keep=False)]
        if len(dupe) and (dupe.groupby("id")[["side","price","amount"]].nunique().gt(1).any().any()):
            raise ValueError(f"{day}: conflicting trade id")
        dedup = tr.loc[tr.id.isna() | ~tr.id.duplicated(keep="first")]
        frames[day] = build(q, dedup, pd.Timestamp(day, tz="UTC").value // 1000)
        sources[day] = {"quotes_sha256": fingerprint(qpath), "trades_sha256": fingerprint(tpath),
                        "quote_rows": len(q), "trade_rows_deduplicated": len(dedup), "eligible_windows": len(frames[day])}
    dates = [d for d in frames if len(frames[d]) >= 100]
    out = {"source": "Tardis Kraken CSV, first UTC day of month; gaps cannot be fully audited",
           "symbol": "BTC/EUR", "target_seconds": 30, "features": FEATURES, "alpha": 10.,
           "sources": sources, "daily_walk_forward": {}}
    outputs = []
    for i, d in enumerate(dates[2:], 2):
        train = pd.concat([frames[x] for x in dates[:i]], ignore_index=True)
        test = frames[d]
        prediction = fit_predict(train, test)
        base = np.full(len(test), train.target_bps.mean())
        y = test.target_bps.to_numpy()
        out["daily_walk_forward"][d] = summarize(y, prediction, base)
        outputs.append((y, prediction, base))
    if outputs:
        out["pooled_oos"] = summarize(*(np.concatenate(x) for x in zip(*outputs)))
    else:
        out["blocked"] = "At least two prior training days and one test day required"
    args.report.write_text(json.dumps(out, indent=2, allow_nan=False) + "\n")
    print(json.dumps(out, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
