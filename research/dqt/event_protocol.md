# DQT on native events (phase 1)

This is separate from the prior regular-clock experiment. Run in the repo:

```bash
python -m research.dqt.event_study --config samples.json --out event-study.json
```

The configuration is a JSON list of samples with `phase` (development or test),
`asset` (e.g. BTC/EUR), `start`, `end` (explicit UTC ISO), `book` (ordered
public vendor L2 hourly Parquets, including the preceding seed), and `trades`
(ordered matching execution Parquets). The implemented adapter is for
CryptoHFTData Kraken Spot, not synthetic candles. Each sample has at most one
UTC day's duration. The pilot has disjoint development (Oct 1) and test
(Dec 6), fixed before inspecting the outcomes; no fold or threshold selected
on that test. The pilot is not long enough to constitute validation.

One observation is one real L2 message (all price-level updates applied
together), or one actual trade, ordered by receive time separately.
Snapshots reset/seed, are not observations. Genuine repeated observations
are retained; no fixed-time grid is created.

- Book stream: mid, log change since the preceding update in the same segment,
  relative spread and top-five order book imbalance.
- Trade stream: traded EUR notional, signed TFI over the last 20 trades
  inclusive of the current event (signed by Kraken aggressor side), and the
  interval between consecutive IDs measured at receipt. This last feature
  includes delivery/clock variation; it is not pure exchange arrival intensity.
- Use only a previously received, at most 2-second-old BBO for trade-event
  labels; equal cross-stream timestamps never establish order. Price labels
  are mid-to-mid and never assume fills.
- Full 1,000-level snapshot required; trim to depth after each message.
  Provider archive has no exchange CRC. Block stale, crossed, unseeded states;
  treat more than 2 seconds of L2 silence as an uncertainty and wait for a new
  snapshot. Missing/unknown trade IDs and invalid trades reset the trade lane.
  Do not reinterpret potentially incomplete snapshots as fully verified.
- Dynamic statistics use exactly N preceding consecutive valid observations in
  the native stream, N = 20/50/100/250/500. Rolling sample standard deviation;
  exact empirical cutoffs match nominal normal tails. Ties use midpoint rank:
  (past below + 0.5 x past equal) / N. Strict comparisons are used for tail
  flags; zero variance gives no z-score but retains the empirical result. A
  sample expected to have fewer than one observation per tail is labeled
  under-resolved, not promoted. Add no noise to a discrete distribution.

Parse and report hits for z at 1.5/2/2.5/3 plus empirical thresholds, separately
for each tail. Primary diagnostic: N=100, k=2, 60s; 50 events is the independent
clock contrast, not an independent trial. Labels at 1/10/50/100/500 subsequent
events of the same stream and 1/10/60/300/1800/3600 elapsed seconds. The
real-time label reads the last valid book at or before its target, rejecting
stale BBO and segment crossings. No label crosses a configured sample end.
Look at first threshold crossings and greedily remove simultaneous or
overlapping events at each horizon. Compare to similarly thinned unconditional
valid decisions and a matched placebo on the same lane at +15 minutes (first
genuine event within 5 seconds). Six-hour block intervals, when at least
four time blocks exist, are descriptive only. Raw mean, median, variance, elapsed holding-time median,
positive fraction and quantile summaries are available in the results.

On price or return shocks, continuation follows the shock direction and
reversal opposes it. For nondirectional variables, upper- and lower-tail
conditional mid returns are measured independently; do not assume trade
direction. Repeated quotes and bursts mean event counts overstate sample size.
Ten held-out dates and 100 non-overlapping events are minimum coverage
checks, not a significance claim. Retain all results. Use genuinely later
samples and do not select parameters on this pilot.

No interaction or execution backtest is launched by this CLI. Phase 2 needs
replication of a single-variable effect before testing at most two signals.
Phase 3 must freeze independent entry direction, zero-crossing/opposite-tail
exit and time cap rules, then simulate at actionable bid or ask with latency,
depth, slippage and costs. Do not infer queue fills or ask for trading keys.
