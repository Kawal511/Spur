# How Spur's Risk Model Compares

What we built, how others solve the same problem, and the final scores. Use this for the final report, a resume or an interview.

**All data here is synthetic.** The scores show how models do on IBM's simulated payments, not on real criminals.

## The short version

- **On fresh data, our final model clearly beat our first one:** PR-AUC rose from 0.578 to **0.679** on 3.45 million payments that neither had seen.
- **On the papers' own test, it is level with the best published result we found:** F1 **81.6** against 80.9 on one split, and **79.4** against 78.9 on the other.
- **It uses only past payments.** The code we checked for ExSTraQt, FraudGT and Multi-GNN also uses payments made after the one being scored, which a live system cannot do.
- **It trained on a laptop** with a 4 GB graphics card.

## Scores against published methods

F1 on HI-Small, in percent. Higher is better.

| Model | F1 | Main idea |
|---|---|---|
| **Our new hybrid** | **81.6** by day, **79.4** by row | XGBoost with 102 past-only features, plus a graph network |
| ExSTraQt | 80.9 by day, 78.9 by row | Network features for every account, then XGBoost |
| TCEE | 77.9 by day | A pretrained time-series model reads each account's history |
| FraudGT | 76.4 by day | A graph transformer that learns which payments matter |
| TeMP-TraG | 75.9 | A graph network that uses the time between payments |
| MEGA-GNN | 74.0 by day | A graph network that groups payments by partner |
| Our first hybrid | 71.7 by row | XGBoost with 55 features, plus our first graph network |
| SALT-Trans | 71.6 by day | Attention built for very busy accounts |
| Multi-GNN | 68.2 by day | A graph network that reads payments in both directions |
| GFP | 64.8 by row | Counts laundering patterns, then XGBoost |
| PNA | 56.8 | A standard graph network |

**"By day" and "by row"** are two ways to split the same data:

| Split | Train | Tune | Test | Payments in the test |
|---|---|---|---|---|
| By day | Days 1 to 6 | Days 7 to 8 | Days 9 to 18 | 863,900 |
| By row | First 60% | Next 20% | Last 20% | 1,015,669 |

Our models skip days 1 and 2 when training, because every account looks new then. Multi-GNN's split is taken from its code, and MEGA-GNN's paper says it uses the same one. TeMP-TraG's split was not checked, and PNA's score is the one listed in the ExSTraQt paper.

**PR-AUC** does not depend on choosing a cut-off. On the by-day test, in percent:

| Model | PR-AUC |
|---|---|
| **Our new hybrid** | **81.2** |
| TCEE | 79.9 |
| FraudGT | 75.5 |
| MEGA-GNN | 74.3 |
| SALT-Trans | 70.2 |
| Multi-GNN | 69.1 |

ExSTraQt does not report PR-AUC. The FraudGT, MEGA-GNN and Multi-GNN figures were measured by TCEE's authors.

## How to read this honestly

- **Level, not proven better.** Our likely range is 77.4 to 84.1 by day and 75.8 to 82.1 by row, and ExSTraQt sits inside both.
- **Our models were each scored once.** Most published figures are averages of several runs.
- **Our test was not completely unseen.** Days 9 and 10 had been scored once with our first hybrid. The by-row test also includes part of day 8, which we used to choose ideas.
- **This test flatters every method.** It includes days 11 to 18, where 59% of the 1,108 payments are laundering. Without them, our F1 drops to 69.4 by day and 68.2 by row.
- **We looked at a limited set of papers.** There may be better results we did not find.

That is why our main result comes from a separate dataset.

## Our main result: a fresh test

Every choice was fixed first. Then both versions scored the same 3,452,878 payments from HI-Medium once:

| Version | PR-AUC | Alerts that are right | Laundering found |
|---|---|---|---|
| First hybrid | 0.578 | 54.6% | 56.4% |
| **New hybrid** | **0.679** | **59.0%** | **62.4%** |

- The gain of 0.101 has a 95% interval of 0.091 to 0.110, so it is very unlikely to be luck.
- It found 93% of laundering that follows a listed pattern, but only 5% of the rest. Published models struggle with the second kind too: Multi-GNN reports 0.5% to 4.3% on HI-Small.
- When its score was 80% or higher, 98.5% of those payments were laundering.

These numbers are lower than the ones above because the test is harder: it has no easy late days, and it uses a fixed alert limit instead of the cut-off with the best F1.

## Our process

1. **Prepare the data safely.** Labels are locked away from the app and the agents. We found and removed two hidden clues: the misleading late days, and row numbers that gave away laundering.
2. **Start simple.** Rules, payment volume and logistic regression came first, so we could see whether complex models were worth it.
3. **Build a first hybrid.** XGBoost and a graph network, joined with weights learned on a day neither had trained on.
4. **Study what it missed, and read the research.** We read the papers above and, for some, their code.
5. **Try one idea at a time.** Each was compared on day 8 with the same model without it.
6. **Keep only what helped.** Several popular ideas were dropped, including ones that worked in papers.
7. **Test once on new data.** The rules were written down before any result was seen.

### What made the difference

Gains on day 8. Rows used different samples, so compare only within a row.

| Step | Before | After |
|---|---|---|
| Habits: is this payment normal for this account? | 0.572 | 0.612 |
| Owner history: what has the person or company behind it done? | 0.612 | 0.638 |
| Training from day 3, when accounts have some history | 0.629 | 0.644 |
| A graph network that counts people, not payments | 0.464 | 0.610 |
| Joining XGBoost with the graph network | 0.650 | 0.674 |

The full list, including the failures, is in [experiments.md](experiments.md).

## How our approach differs

| | Many published methods | Ours |
|---|---|---|
| Which payments a score can use | Often later ones too | Only earlier ones, checked by tests that change or delete the future |
| Type of model | Usually one large model | Two small ones that make different mistakes |
| Final test | The same dataset, with the easy late days | Also a separate dataset, without them |
| Reasons for an alert | Usually not the focus | Plain sentences, such as "First payment from this owner to the other" |
| Hardware | FraudGT: 32 GB V100. TCEE: A40. SALT: RTX A6000. ExSTraQt: a 12-core laptop chip | A laptop with a 4 GB RTX 3050 |

What we learned from others: grouping payments by partner (MEGA-GNN), and describing the network around an account (ExSTraQt). We wrote our own versions and copied no code.

## Ready-to-use wording

**Resume:**
> Built a hybrid XGBoost and graph neural network model for money laundering detection. Raised PR-AUC from 0.58 to 0.68 on 3.45 million unseen synthetic payments, with 59% precision and 62% recall.

**If asked how it compares with research:**
> On the public HI-Small benchmark it scores F1 81.6, level with the best published result I found (80.9), while using only past payments and training on a laptop.

**Do not say** "better than the state of the art", "catches 62% of real laundering" or "tested at a bank". The results do not show any of those.

## Sources

| Method | Paper |
|---|---|
| Dataset | [arXiv 2306.16424](https://arxiv.org/abs/2306.16424) |
| ExSTraQt, and the PNA score | [arXiv 2604.02899](https://arxiv.org/abs/2604.02899) |
| TCEE, and re-runs of other methods | [arXiv 2610.29667](https://arxiv.org/abs/2610.29667) |
| FraudGT | [doi 10.1145/3677052.3698648](https://doi.org/10.1145/3677052.3698648) |
| TeMP-TraG | [arXiv 2503.16901](https://arxiv.org/abs/2503.16901) |
| MEGA-GNN | [arXiv 2412.00241](https://arxiv.org/abs/2412.00241) |
| SALT-Trans | [arXiv 2607.10131](https://arxiv.org/abs/2607.10131) |
| Multi-GNN | [arXiv 2306.11586](https://arxiv.org/abs/2306.11586) |
| GFP | [arXiv 2402.08593](https://arxiv.org/abs/2402.08593) |

Our own numbers: [papers_comparison.json](reports/papers_comparison.json) for the papers' test, made by `ml/papers.py`, and [the phase 2 report](reports/phase2_risk_model.md) for the fresh test.
