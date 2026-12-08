# Phase 5: the ML worker

Everything here learns from simulated worlds, so it shows how the machinery behaves, not how it would do on real customers.
Run it with `python -m ml.worker` (commands in the README). Predictions land in the `ml` schema; the dashboard's **Predict** tab reads them.

## Why a separate worker

Training is slow, scoring is cheap, and a dashboard must never train inside a page load. The worker trains, judges, scores
and checks drift; the dashboard shows finished results.

## The three models

| Task | Question | Candidates | Judged by |
|---|---|---|---|
| Churn hazard | P(a paying customer cancels in the next 30 days) | logistic regression, gradient boosting | log loss, AUC, calibration, decile lift; time split |
| Win-back uplift | How much does an email raise the chance a churned customer returns? | T-learner (logistic), T-learner (gradient boosting) | Qini curve on held-out experiment worlds |
| MRR forecast | MRR 30 / 60 / 90 days ahead | flat, damped trend, customer bridge | rolling-origin backtest error |

- **Churn** reads `gold_customer_snapshot_weekly` (features known on the snapshot date, proven leak-free by a dbt test) and
  `gold_churn_labels_30d`. One extra feature, `recent_churn`, is the churn rate observed among customers snapshotted 35 days
  earlier, whose outcome has already played out; it lets the model notice the whole business getting better or worse.
- **Uplift** needs causal data. Policies can set `holdout_pct`: each churner who becomes reachable is flipped into "email" or
  "holdout" (never emailed, logged as `winback_holdout`). One unit per churn, outcome = came back within 30 days by any route.
  A plain response model would pick people who return anyway; uplift picks people the email changes.
- **Forecast**: the *bridge* decays today's MRR customer by customer with the churn model's own probabilities and adds new MRR at the
  recent arrival pace. Bands are the 10th-90th percentile of past backtest errors, not a formula.

## Validation rules (the part that keeps it honest)

- **Time splits, never random rows.** First 65% of each run trains, 30 days are skipped (a training label looks 30 days ahead),
  the rest tests. Random splits leak because one customer appears in many weekly snapshots. Tested (`tests/test_ml.py`).
- **Champion / challenger on the same holdout.** A new model never replaces the champion because it is newer. Both are scored on the
  same rows; the difference is bootstrapped by customer (rows of one customer are not independent). Promotion needs the paired 90%
  interval above zero and a gain of at least 0.3%. Every outcome is written to `ml.model_events` with its numbers.
- **Drift = two separate questions.** Inputs: population stability index per feature against the training worlds (below 0.10 fine,
  0.10-0.25 watch, above 0.25 alert). Outcomes: actual / predicted churn over the latest matured weeks (outside 0.80-1.25 watch,
  outside 0.67-1.50 alert, needs 25 churn events). `recent_churn` is excluded from the input check because it is itself an outcome.

## What it found (this build)

Churn (21 training worlds, test = later 35% of each run, 449k customer-weeks, 5.0% churn):
gradient boosting AUC **0.684**, logistic **0.676**; the riskiest decile churns about **2.8x** the average. AUC is modest because
churn here has a large unobserved per-customer component (frailty) the features cannot see. That is realistic, not a bug.

Uplift (16 worlds with a 40% holdout; 4 held out; 1,725 units; emailed customers returned 23.8% of the time vs 6.1% held out):
the logistic T-learner (Qini 17.4) beat the gradient-boosting one (8.4). Emailing the top 30% by predicted uplift captures **41%**
of the extra returns (random: 30%). It beats random order clearly (paired 90% interval on Qini difference +2.8 to +28.4) but **does not
significantly beat "email the most recent churners first"** (-5.3 to +15.6). The honest reading: in this world the email works for
almost everyone, so smart targeting adds little over a sensible rule.

Forecast (rolling backtests, 504 origins): flat 20.6% average error, damped trend 2.9%, bridge 2.9% (bridge is better at 90 days,
3.6% vs 4.0%, but the difference is inside the noise, so the champion stays *trend*). Both under-call growth, because the simulated
business keeps improving as popularity rises; the bands are asymmetric for that reason.

Drift: the story run is on **watch** (older customers than in training, PSI 0.21). The `shock_s31` world, where the CEO raises both prices
by 70% in month 15, is an **alert**: actual churn runs 1.53x the prediction (AUC in the recent weeks 0.78, so ranking still works while
the level is wrong). A retrain that includes that world did not significantly beat the champion either, because it can only learn from
the first weeks after the shock. The registry records that decision instead of swapping blindly.

## Win-back, with organic return in the engine

About 10% of churners now come back unprompted (card-failure churners after ~10 days, chosen exits after ~55). The paired-replay study
(`scripts/analysis_ground_truth.py --only winback`) was re-run: see section 6 of `ANALYSIS.md`.

## Limits

- Worlds are simulated from the same rules the models learn, so there is no model-vs-reality gap to measure.
- The uplift sample is small (about 1,700 test units); intervals are wide and shown.
- Features are the ones the dbt snapshot exposes; richer behaviour history would help churn more than any model change.
- The forecast bridge assumes today's arrival pace; it cannot see a future price change or a campaign you have not run yet.
