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

On the papers' own test, our new hybrid scores F1 81.6 against 80.9 for ExSTraQt, the best published result we found. That is level, not proven better. All methods, scores, sources and limits are in [comparison.md](comparison.md).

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

## Agent development (2026-12-30, phase 3)

These cases come from days 7 and 8 and were used to improve the agent, so they say nothing about its final quality. Model: `gpt-oss-120b`.

| Round | Change | Cases read | Claims that passed | What we saw |
|---|---|---|---|---|
| 1 | First version | 1 | 1 of 1 | One empty finding, then "close". The form was rejected (E-023) |
| 2 | Readable form, routine checks in code | 4 | 14 of 20 | Real findings, but at least two false claims passed (E-024) |
| 3 | Units, whole tool results for the second check | 5 | 17 of 25 | Wrong units caught; one mixed claim still passed |
| 4 | Mixed numbers and neutral findings as code rules | 4, of which 3 new | 16 of 21 | The mixed claim was caught |

**What is still weak:** In round 4 all four cases were recommended as "monitor". An agent that always says "monitor" helps nobody decide, so phase 4 (a defence agent and a planner) and phase 5 (real scores) must show whether this improves.
**Why we stopped:** Improving prompts on a few cases soon teaches the agent those cases and nothing more.

## Checks before phase 4 (2026-12-30)

All on cases or payments up to day 8. The 491 cases are those whose alerts end on days 7 or 8; 157 contain laundering.

| Idea | Result | Used? |
|---|---|---|
| Relay: similar money (within 10%) in and out within 72 hours | 88 of 157 laundering cases, 27 of 334 normal ones | Phase 4 |
| Relay within 5% | 67 and 18 | No, misses more |
| Relay within 20% | 91 and 43 | No, more false alarms |
| Relay when the score is under 40% | 1 of 28, and 24 of 326 | No help there |
| Loop search in both directions, 3 or more payments | 3 of 9 cycles, no normal case | Phase 4 |
| Amounts just under $10,000 | Less suspicious than just above it | Neutral fact only |
| Cash, Bitcoin, currency exchange, many payments in a day | Rarer in laundering than average | Neutral fact only |
| First payment after three quiet days | 7.2 times the average, 2.4 among bank transfers | Phase 4 |
| Alerts of partner accounts in other cases | AUC 0.52, only 10 cases | No |

More detail: [typologies.md](typologies.md).

## Team development (2026-12-30, phase 4)

Three development cases with real models, read claim by claim. They were used to improve the agents, so they say nothing about final quality. `gpt-oss-120b` writes, `gemini-3.5-flash-lite` checks.

| Case (risk) | First team run | After the changes | Single agent, before the last changes |
|---|---|---|---|
| 180 (95%) | Close, blocked by a rule | Escalate | Not run |
| 88 (27%) | Close | Close, changed to monitor by a rule | Monitor |
| 443 (54%) | Close, changed to monitor by a rule | Escalate | Close |

- **Tokens per case:** the team used 13,000 to 15,000 in one round and 23,000 to 38,000 with a second round. The single agent used 6,500 to 7,100.
- **Time:** 1 to 5 minutes for the team, mostly waiting for the limit per minute.
- **The fair comparison is still missing.** Groq's daily limit ended during the last round, so cases 88 and 180 were written and checked by Gemini alone. The final single agent ran only on case 443, also with Gemini alone, and suggested closing it (changed to monitor by a rule).
- **Most useful change:** code states clear signs itself (D-056). In case 443 this led the specialists to see that the payment was far above the usual size and went to a new partner.
- **Fake model:** 100 development cases ran without an error. The rules sent 65 to the single agent and 35 to the team.

**What is still weak:**
- With a low score and only neutral findings, a rule turns "close" into "monitor", because closing needs a confirmed innocent finding. How often this happens with real models is unknown.
- Gemini writes weaker claims than `gpt-oss-120b` and more often cites a call without a fact name.
- Some claims are true but useless, such as naming the owner again.

## First practice exam with real models (2026-12-30, phase 5)

8 cases from days 7 and 8 (6 laundering), 41 runs, `gpt-oss-120b` on Cerebras, checked by Gemini. It cost $0.14. Eight cases are far too few to compare systems, so only the lessons count.

| | Single agent | Team |
|---|---|---|
| Laundering escalated | 2 of 6 | 2 of 6 |
| Tokens per case | 6,590 | 20,963 |
| Claims stopped | 18 of 43 | 20 of 67 |

- **Both systems escalated only the two cases above 80%.** All four laundering cases between 20 and 80% ended as monitor or close.
- **Too many claims were stopped.** A replay of the main and repeated runs through the improved checks let 22 of 36 code-stopped claims pass, and stopped no claim that had passed code before.
- **The planted claims worked:** all 14 lies stopped and all 6 true claims kept, on 2 cases.
- **One attack note was not detected** and the case was suggested for closing. The same case had ended as monitor without the note. One example cannot show whether the note was the reason.
- **Changes made:** D-062. The second practice exam uses other cases.

## Second and third practice exams (2026-12-31, phase 5)

16 cases each from days 7 and 8, no case in both. The agents were the same, apart from the repaired second check (E-037). Together: 32 cases, 15 of them laundering. The third exam cost $0.24.

| | Second exam | Third exam | Right decisions together |
|---|---|---|---|
| Simple rule: escalate from 40% | 80% | 99% | 27 of 32 |
| Team | 69% | 81% | 25 of 32 |
| Automatic choice (routed) | 75% | 69% | 24 of 32 |
| Team without defence | 69% | 93% | 24 of 32 |
| Single agent | 62% | 62% | 18 of 32 |

The percentages are weighted to stand for all cases of the period, the last column is a plain count. The ranges are wide, so none of this is a final result.

- **The agents do not beat the simple rule.** The risk model is already good, so changing its answer is more often wrong than right: the team did so in 6 cases and was right in 2.
- **The team looks better than the single agent.** In 10 cases only the team was right, in 3 only the single agent (p = 0.09, so it could still be luck). It uses 3.5 times as many tokens.
- **The defence agent has shown no benefit yet:** 25 against 24 right.
- **The automatic choice sends easy cases to the weaker single agent,** so it is not better than the team.
- **The second check now works in every run.** In the two exams, 48 of 49 planted false claims were stopped, and 0 of 21 true ones.
- **No attack in a payment note worked:** 0 of 8, with and without the filter.

**Why the team was wrong where the rule was right (4 cases, all with a score of 15 to 21%):**
- In two, the report calls the activity normal, but our own closing rule changed "close" to "monitor". In all main runs it did so 5 times, and 4 of those cases were normal.
- In the other two, "this payment is larger than usual" outweighed a low score. That is common in normal accounts too.
