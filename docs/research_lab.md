# Neo Research Lab

**Research Lab** appears in the existing Neo navigation. It is read-only and
does not create strategies, paper sessions, or exchange orders. The dashboard
still binds only to localhost. Do not expose it on a public interface.

## Open in the browser

1. Start the dashboard as usual (`python -m dashboard --port 8000` on the host
   that runs it). For the established VPS SSH tunnel, keep the launcher open.
2. On the existing tunnel, open <http://127.0.0.1:8765/research-lab>. If the
   dashboard runs locally instead, use <http://127.0.0.1:8000/research-lab>.
3. Choose a source, pair and UTC range. Check the coverage panel before reading
   the plots. Use the calendar axis for clock time, the event axis for update
   ordinals. Change plot resolution independently of the indicator window.

The distributed preview is separate from the VPS: unpack it and double-click
`Ouvrir-Research-Lab.command` on macOS, with Python 3 available. It binds to a
random localhost port and uses only the explicitly bundled public capture.
No repository, Nautilus installation, credentials, or Kraken connection is
required for the preview. Closing its Terminal window stops it. If macOS blocks
opening the downloaded launcher, run `bash ./Ouvrir-Research-Lab.command` from
Terminal in the extracted folder. The preview intentionally has no trading
pages.

Hover or focus a **?** next to a chart legend or an indicator in the
inspector for a short definition. Click it for its calculation and a numeric
example. Click the chart first to pin an event while browsing the inspector.
The **Glossaire** button opens all 17 definitions, even before data is loaded.

## Sources and interpretation

The default source is the sealed Kraken recorder data at
`/var/lib/neo-kraken-micro`. The process running the dashboard needs read
access. A missing, inaccessible or empty directory is not evidence that the
VPS has ticks, or that a day is complete. Confirm the recorder is active and
that it is writing **sealed** chunks before drawing conclusions. A source
label identifies the configured source and does not guarantee provenance.
An optional local archive uses `NEO_RESEARCH_LAB_SAMPLE_DIR`; to define other
trusted server-side roots, configure `NEO_RESEARCH_LAB_SOURCES` as JSON:

```json
{"archive":{"label":"Capture Kraken vérifiée","path":"/your/sealed/archive","pairs":["BTC/EUR","ETH/EUR","SOL/EUR"]}}
```

Files ending in `.partial` are never silently counted as sealed. A window
with an interruption or without a trustworthy snapshot must not be interpreted
as continuous L2. Display downsampling limits what is sent to the browser;
calculations must use the native event sequence before thinning. Volume is on
trade events, whereas depth and book features are on book updates. Receipt time
governs the event stream; no synthetic ticks are inferred from OHLCV.

## Scope of this release

Market Explorer and local data-quality inspection come first. The dashboard has
no Oracle, Market Replay, Strategy Builder, trading integration or automated
optimization in this release. These need separate validation of what the user
can see, calculate and export. Data seen in this Explorer are exploratory and
must not be treated as a virgin final test set.

### Implemented measures

- Price panels: actual prints, best bid/ask and `mid=(bid+ask)/2`.
- Volumes and CVD: executed base units, aggressor buy/sell side; CVD sums
  signed base units within the reconstructed segment (the loader may have
  preceding context). It is not a day-to-date total.
- `OBI=(bid_qty-ask_qty)/(bid_qty+ask_qty)` is best-level imbalance;
  `microprice=(ask*bid_qty+bid*ask_qty)/(bid_qty+ask_qty)`. Depth sums the
  available top ten levels on both sides when the raw book can be verified.
- Spread is `10,000*(ask-bid)/mid` in basis points. Log-return is
  `log(mid / previous_mid)` on book events. Realized volatility is the square
  root of summed squared mid log-returns over 30 seconds.
- TFI is (aggressive buy notional minus aggressive sell notional) divided by
  total aggressive trade notional; intensity is the number of trades divided
  by the same trailing window. Default 60 seconds; the operator can set
  `NEO_RESEARCH_LAB_FLOW_SECONDS` between 5 and 300. Duration is measured
  between trades in seconds. Metrics requiring unavailable context are null.
- Pin a chart event to calculate the histogram and empirical statistics on
  the preceding observations of the relevant native stream in the same segment.
  The current value is excluded. Sample standard deviation and tied empirical
  percentile are shown; a constant series has no Z-score. Normal/Student fits,
  rolling covariance/correlation and historical full-book heatmaps are not
  included yet.

The explorer currently bounds scans to one hour, at most 900,000 source rows,
140,000 native points, 48 MB of sealed compressed chunks and 5,000 plotted
points per request. A bound can shorten the result and is surfaced in the
audit. Day manifests inventory file slots, not verified market coverage. Use
an actual smaller UTC range to check quote and trade counts or CRC verification.
