# Research Lab: long history and candlesticks

The default dual view retains the full-range candle overview above a separate
native tick chart and microstructure panels. Click an hour or drag a short
interval in the overview to load the detail; the window selector, precise UTC
start and previous/next controls are also available. For a range over 60 minutes the second chart initially shows sampled genuine
trade ticks across the entire period, without book indicators. The "Ticks sur
toute la période" control restores it after a detailed replay. Short ranges
initially show native ticks. A drag over 60 minutes
centers the selected detail width rather than issuing an unbounded replay.
Detail zoom, crosshair and native distributions do not replace the overview;
the overview marks the selected range and native focus. An empty or failed
detail is explicit, never filled with fabricated ticks. The sidebar audit
describes the detail; the overview separately reports indexed coverage.

The long-trade-tick display uses at most the selected point budget and returns
individual recorded transactions, not OHLC or invented tick prices. When the
budget is exceeded, each temporal bin contributes first, minimum-price,
maximum-price and last print (deduplicated); the total available count and
sampling are explicit. Volumes represent the displayed prints only. The
full-depth native replay still has the 60-minute safety limit.

The Auto view loads native events for ranges up to 60 minutes and switches to
OHLCV candles for longer ranges. A close-price line view is also selectable. The candles use the normalized, actually
executed Kraken trades, not chart samples or synthetic book prices. The UTC
interval is selectable; when necessary it grows to stay within the point
budget. Empty buckets are not filled. Full history uses the selected source's
recorded archive extent. The zoom can be reloaded at a finer resolution or
opened as native ticks (within the 60-minute safety limit). Native distribution
calculations remain disabled for aggregate candles.

The display index is built separately from the dashboard:
```sh
python -m dashboard.research_lab_candles --root /var/lib/neo-kraken-micro
```

It is private, resumable and stored under
`~/.cache/neo-research-lab` (override with `NEO_RESEARCH_LAB_INDEX_DIR`, using
the same directory for the dashboard and the builder). Run it again for newly
sealed files. It consumes sealed gzip members fully, validates their gzip CRC,
indexes only normalized trades, records connection/anomaly markers, rejects
changed/invalid files and leaves raw archives untouched. It does not re-audit
the L2 checksum or certify continuous tick coverage. Partial index results are
clearly labelled; missing/unindexed intervals are not fabricated. Duplicate
trade identifiers in a requested range are counted once. Longer-range candles
show trade price and directional volumes; book indicators and native
distributions require loading the detailed interval.

**Display only:** the index does not change NautilusTrader data, signal inputs,
execution, backtest results, collector settings or trading permissions.
