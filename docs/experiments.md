# What We Tried to Catch More Laundering

Every approach we tested for the risk model, including the ones that failed. Reasons are in [decisions.md](decisions.md), and full results are in [the report](reports/phase2_risk_model.md).

## The winner

**XGBoost plus a graph neural network (GNN), with 102 features, trained on days 3 to 6.**

Tested once on 3.45 million fresh payments from HI-Medium, which no model had seen:

| Version | PR-AUC | Alerts that are right | Laundering found |
|---|---|---|---|
| First hybrid (55 features) | 0.578 | 54.6% | 56.4% |
| **New model (102 features)** | **0.679** | **59.0%** | **62.4%** |

The gain is 0.101, with a 95% interval of 0.091 to 0.110. It found 93% of laundering that follows a listed pattern, but only 5% of the rest.

**Why it won:**
1. **The two parts see different things.** XGBoost is good with facts we calculate, such as "first payment in this currency". The GNN reads the recent payments around both accounts and finds its own clues.
2. **Better questions beat bigger models.** Asking "is this normal for this account and its owner?" helped far more than tuning settings.
3. **The new GNN counts people, not payments,** which is how laundering patterns are defined.
4. **It is simple.** Adding a third model gave no gain we could tell from luck.

## How to read the scores

**PR-AUC** measures how well the model puts real laundering at the top of the list. Higher is better, 1 is perfect, and picking at random scores about 0.001.

| Days | Used for |
|---|---|
| 1 to 2 | History only |
| 3 to 6 | Training |
| 7 | Tuning |
| 8 | Comparing ideas |
| 9 to 10 | Final test of the first hybrid, so no longer fresh |
| HI-Medium days 9 to 10 | The fresh final test, used once |

Quick comparisons used a sample of normal payments, so scores from different tables below are not directly comparable. An **interval** shows the likely range of a gain. If it includes zero, the gain could be luck.

## Ideas that worked

Day 8 gains, each compared with the same model without the idea:

| Idea | Before | After | Kept? |
|---|---|---|---|
| Habits: is this normal for this account? (17 features) | 0.572 | 0.612 | Yes |
| Owner history: the person or company behind the accounts (30 features), on top of habits | 0.612 | 0.638 | Yes |
| Training from day 3 (average of two seeds) | 0.629 | 0.644 | Yes |
| GNN that groups payments by partner | 0.464 | 0.610 | Yes |
| The same GNN trained from day 3 | 0.610 | 0.626 | Yes |
| Combining XGBoost with the GNN | 0.650 | 0.674 | Yes |

## Ideas that did not make it

| Idea | What happened | Why we think so |
|---|---|---|
| Network snapshots inspired by ExSTraQt: money flow, circles, communities | Alone +0.036 for XGBoost, but -0.001 beside the GNN | The GNN already sees the same shapes |
| A second look at the end of the day, or a day later | 0.636 and 0.633, against 0.633 live | One more day adds little |
| Adding LightGBM as a third model | +0.002 on day 8, could be luck. On the fresh test it scored 0.684 against 0.679, but the choice was already fixed | Too similar to XGBoost |
| A separate model for hidden laundering | PR-AUC 0.017 | Hidden cases look like normal payments |
| Raising scores of payments linked to an alert | 0.005 worse; a simpler version 0.001 worse | Links reached only 2 of 364 hidden cases |
| Following accounts that handled laundering before | Matched about 1 in 680 | Hidden cases rarely share accounts with known ones |
| Giving laundering 10 times more weight | Worse for both tree models | It upsets the ranking |
| More tuning of tree settings | Differences of 0.014 or less | Settings are not the limit |
| Currency, bank country and bank totals | Higher scores, but refused | They memorise quirks of the simulator |

## What the published papers do

F1 on HI-Small, using the papers' own way of splitting the data:

| Method | F1 (%) | How it works |
|---|---|---|
| **Our new hybrid** | **79.4** (75.8 to 82.1) | 102 features with XGBoost, plus the new GNN. Uses only the past |
| ExSTraQt | 78.9 | Many calculated network features, then XGBoost |
| FraudGT | 76.4 | A transformer on the payment graph. Another team measured 67.9 |
| Our first hybrid | 71.7 | 55 features with XGBoost, plus the first GNN |
| SALT-Trans | 71.6 | A transformer-based model |
| Multi-GNN | 68.2 | A GNN that reads payments in both directions |
| Graph features with XGBoost (GFP) | 64.8 | Counts patterns, then XGBoost |
| PNA | 56.8 | A standard GNN |

**Fair reading: we are level with the best published result, not proven better.** The gap to ExSTraQt is well inside our own range. ExSTraQt also reports 80.9 on a different split. About 15% of the test payments are from day 8, which we used to choose ideas, so our score may be slightly flattering. Without the late days it drops to 68.2. All our scores are in [papers_comparison.json](reports/papers_comparison.json).

**Why our own report shows lower numbers:**
- **Hindsight.** From their code, ExSTraQt, Multi-GNN and FraudGT also use payments made after the one being scored. A live system cannot. Ours uses only the past.
- **Easy late days.** Their test includes days 11 to 18, which hold 1,108 payments, 59% of them laundering. Flagging every late payment, with no model at all, already gives an F1 of 48.2%.
- The published figures are averages over several runs, and ours is one, so small differences mean little.
- **A different cut-off.** Here the threshold gives the best F1. In our report it gives about 500 alerts a day.

ExSTraQt's code has no licence, so we used its ideas and wrote our own version.

## What still cannot be found

**Hidden laundering** is laundering that follows none of the listed patterns. The dataset's authors describe it as spending disguised as ordinary activity, such as payroll.
- 133 of the 379 hidden payments on days 7 and 8 come from 15 very busy accounts, and nothing we checked separates them from normal payments.
- For the rest, owner history helps lower down the list. In a day 8 check of a similar blend, the top 500 payments held 6% of hidden cases, the top 1,000 held 22% and the top 2,000 held 50%. The extra 1,500 alerts would be right only about 7% of the time.
- Published models have the same problem: Multi-GNN reports finding 0.5% to 4.3% of these cases.

## Ideas for later

- A second, low-priority review list for payments ranked 501 to 2,000. This changes how many alerts an analyst sees, so the owner decides.
- Measuring how many laundering schemes get at least one alert, and how soon.
- Testing what happens when true labels arrive weeks late, as in a real bank.
- Steadier GNN training: a fixed number of rounds and more seeds.

## Repeat it

```
uv run python -m ml.catalog
uv run --group gnn python -m ml.gnn
uv run --group gnn python -m ml.train
```

The comparison with published papers: `uv run --group gnn python -m ml.papers`.

The unused network snapshots: `uv run --group experiments python -m ml.network`.
