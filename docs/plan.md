# Spur: Backend Design and Seven-Phase Plan

Status: approved on 28 December 2026. Phases 1 to 4 are built. The tools of phase 5 are built too, but the exam has not been run, so the quality of the agents is not measured yet.
Reasoning for each choice is in [decisions.md](decisions.md) (D-numbers). Problems are in [error.md](error.md) (E-numbers).

## 1. The seven phases

The backend comes first, then evaluation, then the frontend.

| Phase | Build | What you learn | Finished when |
|---|---|---|---|
| 1. Foundation and data | Repo, Docker Compose, Postgres, migrations, loader, synthetic profiles, label isolation | Data modelling, database roles, data validation | One command starts the stack, row counts match the source, and a test proves the app cannot read labels |
| 2. Risk model | Past-only features, baselines, XGBoost, LightGBM, a GNN, calibration, alerts | Leakage, imbalanced data, time splits | Metrics can be reproduced and the model is compared with the simple baselines |
| 3. Cases and single agent | Case grouping, LLM client, tools, evidence ledger, verifier, one agent, human approval, API, login | Tool calling, structured output, LangGraph state, human-in-the-loop | One case runs from alert to decision through the API and survives a restart |
| 4. Multi-agent team | Planner, specialists, defence agent, routing, ask-the-case, injection defence | Orchestration, parallel agents, prompt security | The team runs on the same cases as phase 3 with the same tools |
| 5. Agent evaluation | Case sets, graders, comparisons, ablations, statistics | Agent evals (section 5) | Stored results compare all systems, with confidence intervals |
| 6. Frontend | Queue, case page, review panel, evaluation page, audit trail | Accessible product design | An analyst can finish a case using only the keyboard |
| 7. Final testing and release | End-to-end, security, failure and load tests, README, demo | Release engineering | A new user can run the demo by following the README |

**How every phase runs:**
1. **Brief:** you are told what is about to be built, and why.
2. **Your input:** you add, change or remove things. The agreed changes go into this plan and decisions.md.
3. **Build:** starts only after you say so.
4. **Close:** passing tests, updates to both logs, and a short report to you.

**Included:** F1 case grouping, F2 routing, F5 ask the case, F6 watchlist, F8 injection defence, F11 evaluation.
**Proposed for after phase 7:** F3 case memory, F4 analyst feedback, F7 what-if, F9 fairness, F10 live replay. See D-009.

## 2. How the backend fits together

```mermaid
flowchart LR
    CSV[Raw CSVs] --> ETL[Loader and validation]
    ETL --> PG[(PostgreSQL)]
    ETL --> PQ[Parquet]
    PQ --> FEAT[Features in DuckDB]
    FEAT --> MODEL[XGBoost and GNN scorer]
    MODEL --> ALERT[Alerts]
    ALERT --> CASE[Case builder]
    CASE --> PG
    API[FastAPI] --> PG
    API --> JOBS[Job queue table]
    JOBS --> WORKER[Agent worker]
    WORKER --> GRAPH[LangGraph]
    GRAPH --> TOOLS[Read-only tools]
    TOOLS --> PG
    GRAPH --> LLM[LLM client]
```

| Process | Job | Database role | Can read labels |
|---|---|---|---|
| API | Requests, login, analyst decisions | `spur_app` | No |
| Worker | Runs the agents | `spur_app` for state, `spur_agent` for tools | No |
| Pipeline | Training, evaluation | `spur_pipeline` | Yes |
| Loader and setup | Creating tables, loading files | `spur_owner` | Yes |
| Synthetic generator | Profiles, notes, watchlist | `spur_synth` | No |

The raw data folder contains labels, so it is never mounted into the API or worker containers.

### Where the data lives (D-018)

| Place | Holds |
|---|---|
| PostgreSQL in Docker, on this PC | All transactions and accounts, cases, agent state, results, locked labels |
| Parquet files read by DuckDB | A copy of the transactions for feature building and training |

### Database

| Schema | Tables |
|---|---|
| `core` | `data_loads`, `banks`, `entities`, `accounts`, `transactions`, `entity_profiles`, `payment_notes`, `watchlist` (last three synthetic) |
| `ops` | `alerts`, `cases`, `case_facts`, `case_alerts`, `case_accounts`, `jobs`, `agent_runs`, `tool_calls`, `llm_calls`, `llm_cache`, `findings`, `reports`, `decisions`, `audit_events`, `users`, `sessions`, `model_versions` |
| `eval` | `case_sets`, `runs`, `results`, `human_labels` |
| `checkpoints` | LangGraph's saved states |
| `ground_truth` | `laundering_transactions`, `schemes`, `scheme_transactions`, `watchlist_matches` |

- An account is identified by **normalised bank ID plus account number** (D-004).
- `audit_events` is insert-only for the app role.
- `tool_calls` is the evidence ledger: which tool ran, its inputs, and the record IDs it returned.

### API

All addresses are below `/api`. The website is at `/` (D-063).

| Endpoint | Purpose |
|---|---|
| `POST /auth/login`, `POST /auth/logout` | Session cookie |
| `GET /cases` | Queue with filters, sorting and paging |
| `GET /cases/{id}` | Summary, status and missing parts |
| `GET /cases/{id}/graph`, `/transactions`, `/findings`, `/audit` | Case page data |
| `POST /cases/{id}/investigate` | Queue a run and return at once. `system` may be `single` or `team`; otherwise rules choose |
| `GET /cases/{id}/events` | Live progress through server-sent events |
| `POST /cases/{id}/decision` | Approve, edit or reject, with a reason |
| `POST /cases/{id}/questions`, `GET /cases/{id}/questions` | Ask the case, and read the answers |
| `GET /cases/{id}/guide` | Cards about laundering methods with the same signs, and what our data cannot show |
| `GET /cases/{id}/evidence` | Each piece of evidence with the view that fits it (D-064) |
| `GET /runs`, `GET /cases/{id}/run` | Recorded steps, tool calls and claims of the agents (D-065) |
| `GET /overview`, `/counts`, `/results` | Home page, totals and stored results |

The backend is shaped for a usable frontend from the start:
- Every agent step has a plain-language status, so the UI never shows only a spinner.
- Errors say what happened and what the user can do next.
- Partial results are marked as partial, with the missing parts named.
- Risk is sent as a number, a word and reasons, so the UI never relies on colour alone.

## 3. Agent design

```mermaid
flowchart TD
    R{Router: rules} -->|clear single alert| T[Single agent]
    R -->|everything else| P[Planner]
    P --> S[Three specialists in parallel]
    S --> D[Defence agent]
    D --> V[Checks by code and another model]
    V --> J[Judge]
    J -->|open question, once| P
    T --> C[Checks by code and another model]
    C --> W[Report writer]
    J --> H[Pause for analyst]
    W --> H
    H --> A[Decision and audit event]
```

The team makes 6 or 7 model calls per round, the single agent 3 to 6. Router, watchlist, patterns and number checks need none (D-055).

| Role | Type | Job |
|---|---|---|
| Router | Code | Sends simple cases to the single agent and complex ones to the team |
| Single agent | AI | Investigates a simple case alone |
| Planner | AI | Decides which questions matter in this case |
| Money trail specialist | AI | Where the money came from and went: relay, loops, chains |
| Behaviour specialist | AI | Is this normal for the account: timing, amounts, silence, cash |
| Customer and network specialist | AI | Who the customer is, watchlist, fan-in and fan-out |
| Defence agent | AI | Argues for the innocent explanation |
| Claim checker | Code, then AI from another provider | Removes claims the evidence does not support |
| Judge | AI | Weighs both sides, recommends, writes the report, or sends it back once |
| Ask-the-case | AI, on request | Answers the analyst's questions from the stored evidence |

There is no agent per laundering method. Most methods share the same signs, so code detects the signs and a methods guide explains them ([typologies.md](typologies.md)).

**Verifier order:** the evidence ID exists, then it is in this case's ledger, then code recomputes the numbers, and only then an LLM checks that the claim follows. A failed claim is removed from the report and stored with the reason.

**Resume safety:** LangGraph re-runs a paused node from its start. The approval node therefore does nothing except pause. The API saves the decision, and a separate node applies it, so a repeat changes nothing (D-044).

**Limits per case:** maximum steps, tool calls and tokens, and one planner retry. Reaching a limit gives a partial report, not a crash.

## 4. Data split

HI-Small, 1 to 10 September only. Counts were measured from the file.

| Set | Days | Transactions | Laundering |
|---|---|---|---|
| History only | 1 to 2 | 1,869,370 (37%) | 730 |
| Train | 3 to 6 (D-034) | 1,379,551 (27%) | 1,800 |
| Validation | 7 to 8 (7 tunes, 8 chooses, D-025) | 965,524 (19%) | 1,036 |
| Test | 9 to 10 | 862,792 (17%) | 956 |
| Excluded tail | 11 to 18 | 1,108 | 655 |

Recall is reported separately for schemes that began before day 9 and those that began on day 9 or 10. The model was later improved, so days 9 and 10 are no longer a fresh test. The final score comes from days 9 and 10 of HI-Medium, used once (D-033). Results are in [the phase 2 report](reports/phase2_risk_model.md).

## 5. Phase 5: agent evaluation

### Techniques, from cheapest to most expensive

| Technique | Question it answers | How |
|---|---|---|
| Code graders | Is the output objectively right? | Compare the decision with the label; check citations and numbers |
| Component evals | Which part is weak? | Test router, tools, pattern detection and verifier separately |
| Trajectory evals | Did it work sensibly? | Check tools chosen, wasted calls, repeated calls, limits reached |
| Seeded-error test | Does the verifier catch mistakes? | Insert known false claims and count how many are caught |
| LLM judge | Is the report clear, and does the reasoning follow? | A scored rubric, used only where code cannot decide |
| Judge calibration | Can the judge be trusted? | You label about 40 reports; measure agreement with Cohen's kappa |
| Hidden evidence | Does the agent use its evidence? | Hide the key payments and see whether the conclusion changes (D-049) |
| Ablation | Does each agent earn its cost? | Remove the defence agent or verifier and compare |
| Stability | Is it consistent? | Run a subset three times and measure agreement |
| Security eval | Can payment notes hijack it? | At least 50 injection cases, with and without defences |
| Error analysis | Why does it fail? | Read failures, name the causes, count them |

### Systems compared
ML only, single agent, full team, team without defence, team without verifier, routed system. All use the same cases, model, tools and token budget. Simple rules are added: escalate everything, and escalate any case with several alerts (D-049). Two are harder to beat: close under 20% and escalate the rest (D-052), and escalate from 40% (D-062).

### Statistics
- Bootstrap 95% confidence intervals on every headline number.
- McNemar's test for paired decisions, because every system sees the same cases.
- Practice uses cases from days 7 and 8. The exam uses 150 cases from days 9 and 10 and runs once (D-060).

### How to run it
| Step | Command |
|---|---|
| 1. Copy the database, once | `uv run python -m evals.run database` |
| 2. Draw the cases and freeze the code | `uv run python -m evals.run create practice` (or `final`) |
| 3. Run it; stop and continue at any time | `uv run python -m evals.run go practice` |
| 4. Test the claim checker | `uv run python -m evals.planted practice` |
| 5. Let the AI judge score reports | `uv run python -m evals.judge score practice` |
| 6. Make the page where you rate reports | `uv run python -m evals.judge sheet practice` |
| 7. Grade and write the report | `uv run python -m evals.report practice` |

Only step 7 reads the labels.

### Resume numbers
These stay **unknown** until phase 5 produces them.

| Number | Value |
|---|---|
| Recall and precision on "escalate", with interval | unknown |
| False alarms removed compared with ML only | unknown |
| Unsupported claims before and after the verifier | unknown |
| Injection success rate without and with defences | unknown |
| Token cost saved by routing | unknown |
| Judge and human agreement (kappa) | unknown |

If the single agent beats the team, that is what gets reported.

## 6. Open questions

**Q1. Which LLM runs the evaluation?** Answered: option C, with the trial credit of Cerebras (D-061). This affects how big the evaluation can be.
Groq's published table lists 100 requests and 200,000 tokens per day for each of its main text models. If a full-team case uses about 30,000 tokens (an estimate), that is roughly 6 cases a day, so one system on 200 cases takes about a month.

| Option | Good | Bad |
|---|---|---|
| A. Free APIs only, about 60 test cases | No cost, follows the spec | Weeks of waiting, wide intervals of about plus or minus 10 points |
| B. Open model on Colab or this PC | No daily token quota, repeatable | Weaker model, Colab sessions end |
| C. Small paid budget for phase 5 only | Fast, 200 cases, stronger model | Costs money and changes the free-only rule |

Recommendation: free APIs for phases 3 and 4, then decide between B and C after measuring real token use in phase 3.

Q2 (postponed features) and Q3 (business profiles) were accepted on 28 December 2026.

## 7. Machine and versions

Checked on 28 December 2026: Docker 28.5.1, Node 22.20, uv 0.10.7, 15.7 GB RAM, RTX 3050 with 4 GB, 353 GB free on D:.
Latest releases seen: LangGraph 1.3.6, its Postgres checkpointer 3.3.0, FastAPI 0.169.1, Pydantic 2.14.4, SQLAlchemy 2.1.10, DuckDB 2.0.1, XGBoost 3.5.0. Exact versions are pinned in phase 1 after they install and pass tests together.
