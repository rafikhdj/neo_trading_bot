# Backtest reliability and experiment management

## Audit findings (1 December 2026)

**No accumulation demonstrated.** The existing runner creates a new native
`BacktestNode` and engine/cache for each execution and disposes them afterwards.
The same native config ID is a config fingerprint, not a shared account. Output
UUIDs identify experiments separately. New integration tests compare successive
runs, changed windows/capital, a return to the original configuration, and
BTC/EUR versus ETH/EUR: balances, economic fills and metrics remain independent.
Native randomly generated order IDs and run timestamps need not match.

**Missing data are real, not a plotting omission.** The local BTC/EUR 5-minute
catalog has 5,671 bars out of 12,285 expected between its first and last close
(46.162% coverage). Missing close timestamps, UTC:

- 30 October 02:30–03:10: 9 bars.
- 4 November 12:50–20 November 08:55: 4,562 bars.
- 24 November 11:30–1 December 13:40: 2,043 bars.

The original Parquet already contains the November gap: last open before it is
4 November 12:40, next open is 20 November 08:55. Native conversion moves opens
forward five minutes to closed-bar timestamps; it did not remove these bars.
The last catalog gap separates the original cache from 24 subsequently fetched
REST bars. Why the upstream collector/history acquisition missed the earlier
interval cannot be determined from the cache alone. No interpolation or implicit
backfill was attempted. [Audit snapshot](data_quality_snapshot.json) records the
public data hashes; this is a dated local snapshot, not a promise of coverage.

**Historical availability clock bug confirmed.** Those 24 REST bars shared
`ts_init=2026-12-01T15:41:47.844045Z` (download time), despite closes between
13:45 and 15:40. Nautilus sorts by `ts_init`; it could place fills at reception
time or exclude valid bars from a requested earlier period. This also exposed
the mixed fractional ISO parsing bug in metric generation.

The correction is in data conversion, not the execution engine: new historical
REST imports assign close time to both native clocks. The backtest catalog view
normalizes existing historical Bar availability to its close, filtering on
close timestamps before native engine loading. Original Parquet/catalog files
are unchanged. Both raw and normalized input SHA256 hashes and the number of
corrected records are recorded. Tick/book clocks are unchanged. Streaming
`chunk_size` configurations containing delayed historical bars are blocked;
use an eager run. This historical OHLCV convention does not simulate publication
latency; deliberately delayed market data should use an appropriate native
research configuration outside this historical Bar reader.

An actual 24-bar Momentum replay now covers precisely 13:45–15:40 and its fill
is timestamped 14:50, rather than at download time. Synthetic tests verify equal
financial results with normal versus reception-stamped bars, original catalog
preservation, and bounded-period selection.

**Metric conventions differed.** Cash falls when purchasing inventory; it is not
total performance. Account equity is native cash plus marked inventory (or margin
account unrealized P&L). The dashboard now records separate cash total/free,
position valuation, initial/final equity, total net P&L, realized native net P&L,
and the unrealized reconciliation residual. Fees are native confirmed fill
commissions grouped by currency. Gross P&L before commissions is available only
when those fees can be expressed in the account quote currency without invented
FX. Slippage is embedded in native fill prices: the model/seed are recorded,
but no fictitious separate counterfactual slippage cost is reported.

Total return is `final_equity / initial_capital - 1`. Monthly returns compound
from the same marked-equity endpoints and initial capital, rather than cash.
An explicit initial-capital anchor includes the first fill's fee in drawdown;
the virtual anchor does not create an extra month in monthly reporting. Sharpe
and drawdown still use Nautilus native statistics. Sharpe downsamples intraday
returns geometrically into UTC daily bins and uses 365 days; undefined values
remain null. Flat indicator warmup is included. Native engine/Tearsheet statistics
retain their own position/252-day conventions and are labeled separately; they
are not overwritten to pretend to be account-equity returns. Expectancy and win
rate use closed native position lifecycles/snapshots, including native realized
commissions. Fills, filled orders and closed trades are distinct counts. Open
positions are not forcibly liquidated.

## Run storage and reproduction

Keep the existing native experiment location and stable URLs:

```text
runtime/experiments/<unique_id>/
  config.json             # exact effective native config, including seed/models
  manifest.json           # date, code hashes, strategies, data references, version
  strategy_sources.json   # selected local strategy source + hash-match indicator
  metrics.json
  data_quality.json
  result.json             # or error.json
  overview.json           # compact discovery index, not shared trading state
  orders.csv
  order_fills.csv
  fills.csv
  positions.csv
  trades.csv              # native position lifecycles, not rebuilt fill matching
  equity.csv
  report.html             # standalone research metadata/accounting report
  tearsheet.html          # native report when enabled
```

Strategy-based grouping is provided by the dashboard index rather than a second
folder tree or copied dataset. Previous runs stay in place. `exist_ok=False`
prevents overwriting. States are `running`, `completed`, `failed`; legacy `error`
is still readable. Ordinary failures persist their config, safe error, manifest
and audit. A running marker whose owner process no longer exists becomes failed
on discovery, without executing anything. This local PID check is not a
multi-host job scheduler and cannot detect a hung live process or PID reuse.

Code provenance includes selected strategy hashes, source snapshots, an
integration-source hash and exact Nautilus version. Dependencies remain pinned
in `requirements-lock.txt`. Data references point to native catalog streams with
raw/normalized record hashes, bounds and counts. Keep the referenced catalog or
export its run data to reproduce a result; a hash is not a data backup. For
multi-asset/margin research preserve the native instrument snapshots too.

```sh
source "$HOME/.local/share/neo_trading_bot/nautilus-1.231/bin/activate"
python -m backtest --strategy moving_average --instrument BTC/EUR.KRAKEN \
  --minutes 5 --start 2026-10-20T00:00:00Z --end 2026-10-30T02:25:00Z
# An incomplete range is rejected by default. Deliberate gap exception:
python -m backtest --strategy moving_average --instrument BTC/EUR.KRAKEN \
  --minutes 5 --allow-gaps
# Reuse a saved native configuration, without overwriting the old run:
python -m trading backtest --native-config runtime/experiments/RUN_ID/config.json
python -m dashboard
```

The override is in `data_quality.json`/manifest and must be supplied again for a
reproduction with gaps. It never allows corrupt/duplicate/unaligned/unclosed
bars. Counts include missing requested boundaries; selecting a continuous subset
is preferable to an override. Requested periods use inclusive native **close**
bounds. Tick/book inputs get native catalog provenance/hash/count/order checks;
OHLCV coverage percentages do not apply to irregular event streams. Native
validation remains responsible for their market-specific semantics.

## Dashboard and export

The strategy page separates Overview (current documented quantitative hypothesis,
formulas/defaults), Backtest History (all recorded runs), and Run Details (only the
selected run). Selecting a run reads persisted JSON; it never submits a backtest.
Exact selected parameters and source hashes are in Run Details, independently of
current defaults. Legacy runs show unavailable new fields as unknown; they are
not silently audited or recalculated. Runs produced before the availability-clock
fix retain their original results; rerun them before relying on their timing.

Select at least two runs to compare parameters, P&L, return, Sharpe, drawdown,
commissions, trade counts and equity normalized by initial capital. Differences
in periods, funding, instruments, execution assumptions, strategy versions or
dataset hashes trigger a warning. A warning does not make incomparable
experiments equivalent. Data gaps are shaded on charts; the equity trace does
not connect across a known missing interval. Histograms use numeric return axes,
not the date axes of price charts, and clearly describe variable observation
cadence. Sharpe uses daily bins, not that histogram's irregular cadence.

Use **Exporter Research ZIP**, optionally **ZIP avec données**. HTTP equivalents:

```text
/api/export?id=RUN_ID
/api/export?id=RUN_ID&market_data=1
```

Exports use a fixed artifact allowlist, never `.env` or arbitrary neighboring
files. Credential-named fields are redacted across JSON/CSV/HTML artifacts. Market
bars are removed from result.json in the base ZIP and added as `market_data.csv`
only on opt-in, using the run's stored bars rather than a changed current catalog.
Those CSVs retain instrument, timestamp and OHLCV values (plus recorded visual
indicators), not native binary precision/types; the catalog hashes/snapshots are
still needed for a bit-exact native replay. Optional tick/book export is not
implemented: a run with no saved bars returns an explicit refusal instead of
substituting current market data. Historical legacy ZIPs contain only artifacts
that actually exist; missing metrics/data are not fabricated.

No new dependencies, quantitative strategies, live engine changes, account access
or orders are part of this work. Existing local market-data changes and `.env`
are excluded from the PR.

## Validation

Commands (native environment, no Kraken credentials/network):

```sh
python -m pytest test/test_experiment_management.py test/test_native_trading.py \
  test/test_native_dashboard.py test/test_native_data.py -q
python -m pytest -q
```

**Final targeted suite: 65 passed. Full suite: 240 passed, 0 failed, 0 skipped.**
`pip check`, unused-import checks and `git diff --check` also pass.
No pre-existing failure remains in this branch. Tests include independent deterministic
runs, different parameters/instruments, ledger reconciliation, compound monthly
returns, first-fee drawdown, missing/duplicate/unordered/unaligned data, explicit
override, reception-clock normalization including bounded queries, persistence
and failed-run recovery, HTTP ZIP export, optional market data, credential
redaction and path rejection. Chrome checks cover launch with modified parameters,
selection without recalculation, comparison warning/normalized curves, desktop
and mobile. Temporary preview services are stopped afterwards.

The initial in-development suite failures were thirteen existing fixtures asking
for absent boundary bars (one last-fill fixture and twelve signal fixtures).
Their periods now use the actual first/last closed candles; the signal formulas
and expected outputs are unchanged. No test exclusion or xfail was introduced.

Official source at the pinned release:
- [Native engine event ordering](https://github.com/nautechsystems/nautilus_trader/blob/v1.231.0/nautilus_trader/backtest/engine.pyx).
- [Native query/range handling](https://github.com/nautechsystems/nautilus_trader/blob/v1.231.0/nautilus_trader/backtest/node.py).
- [Native reports/snapshots](https://github.com/nautechsystems/nautilus_trader/blob/v1.231.0/nautilus_trader/analysis/reporter.py).
- [Native daily compounding](https://github.com/nautechsystems/nautilus_trader/blob/v1.231.0/crates/analysis/src/statistic.rs).
