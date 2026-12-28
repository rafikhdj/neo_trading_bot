# Research Lab: long history and candlesticks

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
