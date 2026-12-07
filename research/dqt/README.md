# Dynamic Quantile Trading: event study only

Run from the repository root:

```bash
python -m research.dqt.study --data /path/to/verified-tardis-csv --out /path/to/study.json
```

Files are named `YYYY-MM-DD-{BTC,ETH,SOL}-{quotes,trades}.csv.gz` (the asset tag
may be omitted for BTC); each file must have a trusted sibling `.headers` with
the provider's file checksum. Multiple roots are allowed; the last wins for a
duplicate asset/day. No private Kraken requests, order routing, collectors or
execution models. Do not commit raw data, headers or outputs to this repo.

## Fixed design

Input is real Kraken EUR BBO with receipt and venue clocks. Only use information
available by t, with availability max(exchange time, receive time). Reject
large clock inversions, crossed/invalid BBOs and stale endpoints (>30 seconds);
censor labels spanning a BBO silence of more than 120 seconds. Unchanged BBOs
and unobserved quote-feed outages cannot be distinguished reliably with L1.
No day-to-day stitching or bar-derived ticks. Signed flow is accepted only
where trade IDs can be audited, with missing-ID spans excluded.

R_f(t)=log M(t)-log M(t-f). Estimate rolling mean and sample volatility on
returns through t-f only. Z=(R_f-mu)/sigma. Use 95% window occupancy (minimum
five valid observations); zero sigma makes the event undefined. Test signed
reversal (-sign Z times future log return) against continuation (+sign Z).
Also inspect the two tails separately for spot-only interpretation. Student
has fixed 5 degrees of freedom, scaled to unit variance; match the normal tail
probability before comparison. Empirical rolling quantiles are past-only and
omitted if the window cannot support at least one observation at the target
tail. No tuning on December.

| Segment | Calendar dates on archive |
| --- | --- |
| estimation and integrity dry-run | before Sep 1 |
| exploratory selection, no promotion | Sep and Oct |
| walk-forward diagnostic, fixed | Nov |
| DQT holdout, fixed | Dec |

Only the exploratory segment runs the full 4x4x4 grid across the three
detectors and the six label horizons, with unsupported empirical cells omitted.
The primary comparison is fixed at 5s / 30min / k=2 / future 60min (normal).
Student and empirical versions at equivalent probability are diagnostics.
Daily estimates walk forward (no globally trained model); labels may not cross
day/split boundaries, so up to three hours at the end of each UTC day are
purged depending on horizon. The public monthly samples are a convenience
sample, not independent days in each regime. Some files were previously used
for other Neo experiments, never for model selection in this DQT trial.

Report raw payoff and reference, with a paired same-day +6h placebo if
available. Direction of each event is preserved. Six-hour time-block bootstrap
(seed 42, 2,000 draws), descriptive if few distinct blocks/days; even with many
ticks, overlapping labels do not imply independent events. Qualification
requires at least 10 held-out dates, 20 6h blocks and 100 non-overlapping primary
windows, then real replication vs placebo and cost feasibility. These floors
are necessary, not sufficient, and the code does not launch a trading strategy.
For H3, split high/low volume and spread separately against the causal trailing
median, align the sign of BBO-quantity imbalance (L1) and aggressive EUR TFI with
the shock, and stratify rolling sigma separately. L2 top-five requires additional
same-day depth archives; L1 is not relabeled as L2. No feature combinations.

The fee floor is a gross price hurdle only; report no invented realized net
returns. All market data and generated experiment artifacts stay private.
