# Methods and reproducibility

These are research protocols. Only outputs actually emitted by the scripts are implemented estimates. No evidence here establishes profitability or university endorsement.

## Before viewing outcomes

Record experiment ID, data revision, venue, settlement feed, instrument, currency, time zone, UTC cutoff, observation availability, label end, target, features, baseline, prompt version, model settings, primary metric, minimum effect and costs. Predeclare whether a missing prediction is a Skip or a failed run. Use separate append-only logs per model and the same opportunity set. Freeze the first primary forecast including abstentions. Keep historical outcomes in a separate evaluation step. Never input a ledger containing labels into the predictor.

## What each family measures

| Family | Definition and null | Failure check |
|---|---|---|
| Trend / momentum | Above previous 20 closed highs, measured at close t. Earliest entry t+1. Compare with the same holding period and exposure. | channel20 includes t, so cannot implement this test by asking for channel20 > 1. Use prior_high20 and breakout20 instead. |
| Mean reversion | A close two rolling standard deviations below the mean is a candidate. Compare the next h-bar net return with matched controls. | Re-estimate by volatility regime defined before entry. Avoid treating a z-score as a Gaussian tail probability. |
| Volatility | rolling variance and EWMA, v(t+1) = λv(t) + (1−λ)r(t)². Fix λ before testing. | EWMA in signals uses λ=0.94 and log returns with zero conditional mean, per bar. For a separate GARCH(1,1) experiment require ω>0, α,β≥0 and α+β<1 for finite unconditional variance. Refit on past data only. |
| Flow | Signed taker volume and displayed imbalance are separate variables. | A resting book may be withdrawn. Never infer executed OFI from one static book. |
| Binary | Midpoint proxy = (ask Up + 1 − ask Down)/2, clipped by code. Net = payout × shares − total cost. | Method, feed and tie policy must match. Without payout rules, do not score a tie. |
| Perp | Estimate P(target first), P(stop first), P(timeout) on complete paths. Weight conditional net payoffs by those probabilities. | The advisor only illustrates a two-outcome scenario. The journal prioritizes the stop on ambiguous bars and leaves missing exact expiries open. |

## Evaluation recipe

1. Partition by time into development, calibration, rolling future tests and an untouched final interval. Drop examples whose labels cross a boundary. Fit scalers and probability calibration only on already settled outcomes. Never pick λ or a prompt on the final test.
2. Compare against historical frequency, sign of the current gap and the unchanged market proxy on identical rows. Compute Brier mean((p−y)²) and log loss −mean(y log p + (1−y) log(1−p)). State clipping before use. Assess calibration with predeclared bins, counts, average estimate and realized rate. Accuracy alone rewards majority classes.
3. Replay the quote still valid when the response arrives, with executable side and size. Report forecast accuracy separately from fill rate. Repeat with common arrival across models, then hold IDs fixed to isolate selection. Give P50/P95, gross, total fees, net, drawdown and removal of best trade. Avoid counting spread twice. Only compare like currencies and exposure.
4. For a research claim, resample paired day blocks, keeping all models together. State seed, block count and length, replicates and percentile interval. With few independent blocks show descriptive results only. Compare the upper 95% bound for paired Brier difference with zero and separately the lower bound for net per opportunity with zero and the baseline. Stress costs and delays. No positive claim if the relevant bound fails.
5. Preserve all attempted rules. The random timing diagnostic is separate from the family-wise test. Use skills/strategy-check/scripts/validate.py --panel on a complete paired advantage panel for White’s Reality Check. Local trial history deters accidental reuse within one file. It cannot enforce a holdout across machines or renamed logs.

## Literature and limits

- [Lo, Mamaysky & Wang](https://www.nber.org/papers/w7613) motivate algorithmically testable technical patterns. Their equity sample does not validate a crypto rule.
- [Bollerslev](https://ideas.repec.org/a/eee/econom/v31y1986i3p307-327.html) models conditional variance. Direction requires a separate hypothesis.
- [Cont, Kukanov & Stoikov](https://arxiv.org/abs/1011.6402) distinguish order flow imbalance from volume.
- [Gneiting & Raftery](https://doi.org/10.1198/016214506000001437) motivate proper probability scores.
- [Sullivan, Timmermann & White](https://doi.org/10.1111/0022-1082.00163) address data snooping across technical rules.
- [Bajgrowicz & Scaillet](https://ideas.repec.org/a/eee/jfinec/v106y2012i3p473-491.html) motivate cost and persistence checks.

## Binary execution and calibration

Use [Decision Lab](../skills/decision-lab/SKILL.md#calibrated-expected-value-and-execution-replay) for a frozen, matched history. For raw selected-side score p let b = min(9, floor(10p)). In that bin with n observations and w wins, estimate (w+b+0.5)/(n+10). This is a fixed prior centered at the bin midpoint with strength ten. It can distort extreme probabilities. Check paired Brier scores, opportunity counts and coverage on later dates. Never select history by successful execution. The history must include only one version and horizon and exclude the current contract.

At decision, upper bound the raw ask by (estimated payout − margin)/(1 + premium fee fraction) − additional slippage. The delay check cannot raise this limit. Walk the asks up to budget, charge fees and reject a partial book, excessive spread or impact. The five-level imbalance is displayed resting quantity, not executed flow. Missing depth precludes an executable result. Historical trades can support a separate sensitivity study only. A cost floor at the full unit payout blocks even a perfect forecast. Restrict this model to two-outcome unit payouts without fractional settlement.

The advisor uses its venue-specific fee calculator and a conservative adverse update when the market moves. Its empirical history is optional and identified in the response. The watch rechecks the advisor's binary constraints. Neither branch places orders.
