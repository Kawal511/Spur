![Spur. Money leaves a trail. Follow it.](docs/images/banner.svg)

**Spur is a multi-agent platform that investigates suspected money laundering.** A risk model raises alerts, a team of AI agents collects evidence and argues both sides, code checks every claim, and a person makes the decision.

[The problem](#the-problem) · [App flow](#app-flow) · [Pages](#the-pages) · [Generative interface](#generative-interface) · [Architecture](#architecture) · [Agents](#the-agents) · [Results](#results) · [Research](#compared-with-research) · [Run it](#run-it) · [Use your own data](own_data/README.md) · [Security](docs/security.md)

| 59% right | 62% found | 81.6 F1 | 48 of 49 |
|---|---|---|---|
| of the alerts, on 3.45 million payments the model had never seen. That is about 476 times better than a random pick | of all laundering in the same test. It is 93% when it follows a known pattern, and 5% when it does not | on the public benchmark, level with the best published result we found (80.9) | planted false claims were stopped by the claim check, in practice runs |

All results come from **synthetic payments**. They say nothing about real criminals or a real bank.

---

## The problem

Banks must look for money laundering, but laundering is rare and hides among normal payments. In the data used here, about 1 payment in 1,000 is laundering. That creates three problems:

| Problem | What Spur does |
|---|---|
| **Too many alerts.** Simple rules mostly flag normal payments. In our test, only 1.3% of their alerts were right | A model ranks payments by what happened before them, so analysts start with the most likely ones |
| **Slow case work.** For each alert, someone has to find the accounts, follow the money and write it up | Agents collect the evidence, draw it and write a draft |
| **AI that sounds right but is not.** A language model can invent a number or be tricked by a payment note | Every claim must point to a stored record. Code checks it, and unproven claims are removed |

**What Spur does not do:** it never closes or reports a case by itself. The AI writes a draft, and a person decides.

---

## App flow

![From five million payments to one decision, in six steps](docs/images/flow.svg)

---

## The pages

An analyst goes from all cases to one decision, page by page:

| 1. Sign in | 2. Home: what needs me today? |
|---|---|
| ![Yellow sign-in page with the Spur logo](docs/images/screen-signin.png) | ![Home page with the next case and cases grouped by pattern and risk](docs/images/screen-home.png) |
| **3. Cases: choose one** | **4. Case: what happened?** |
| ![List of all cases, each with a small drawing of what the money did](docs/images/screen-cases.png) | ![Case page with the money trace, the draft and the evidence](docs/images/screen-case.png) |
| **5. Evidence: what proves it?** | **6. Agents: how did they work?** |
| ![Evidence page: eight accounts paid one, drawn as a fan](docs/images/screen-evidence.png) | ![Agents page: the conversation of the team, with a drawing inside](docs/images/screen-agents.png) |
| **7. Ask: what else do I want to know?** | **8. Decide: escalate, monitor or close** |
| ![Question page: the answer comes with a bar that shows how long the money stayed](docs/images/screen-ask.png) | ![Decision page with three choices, a reason and the report](docs/images/screen-decide.png) |

| Page | What you do there |
|---|---|
| **Home** | See the next case, search a name or case number, and pick a pattern such as "Came back" |
| **Cases** | Filter all cases by pattern and risk, and sort them. Each card draws what the money did, so you can compare cases before you open one |
| **Case** | Follow the money, read the AI's draft, and see the accounts and payments. Start an investigation if there is none yet |
| **Evidence** | Go through one piece of evidence per page: the drawing, why it matters, what could innocently explain it, and how it was checked |
| **Agents** | Open any investigation and read the conversation of the agents, live or afterwards. A run continues where it stopped after a restart |
| **Ask** | Ask about the case. Answers use only its evidence, and Spur says so if the evidence does not contain the answer |
| **Decide** | Choose, give a reason, and edit the report. The AI's draft is only a suggestion |
| **History** | See who did what and when in a case. Entries are only added, never changed |
| **Results** | Compare the risk models, and see how often people followed the AI's draft |
| **Account** | Change your password |
| **People** | For administrators: add people, give them a role, or stop their sign-in. Administrators cannot see cases |

---

## Generative interface

Most tools show every case in the same table. In Spur, **the evidence builds the page**. The same screen turned into four different ones here, because the money did four different things:

| The money came back | The money was split and joined |
|---|---|
| ![Case 250: three payments drawn as a loop](docs/images/view-loop.png) | ![Case 432: money split over four accounts and joined again](docs/images/view-split.png) |
| **The money was spread out** | **The money was passed on** |
| ![Case 310: one account pays five, drawn as a fan](docs/images/view-spread.png) | ![Case 258: a bar shows that the money was held for 42.7 hours](docs/images/view-held.png) |

The stops on the line change too: each case gets only the stops for which evidence exists. Cases 250, 432 and 310 were investigated with the built-in fake AI for these pictures.

### How a page is generated

![An agent names evidence, rules choose the view, and code draws the records](docs/images/generative-ui.svg)

**The AI never writes the page.** An agent only names the records it relies on. Fixed rules in [views.py](backend/spur/api/views.py) then choose one of eleven views, and the times and amounts come from the database. So the AI cannot invent a number in a chart, and the same evidence always looks the same.

### Where you see it

| Place | What is generated |
|---|---|
| **Case page** | The line with its stops, the list of evidence and the money trace |
| **Evidence page** | The drawing, its headline, why it matters and what could innocently explain it |
| **Agent conversation** | Each agent speaks with the drawing that fits its claim. You can watch the run live or play it again |
| **Ask a question** | The answer comes with the matching drawing, which can also be read as a table |
| **Home page** | Cases are grouped by the pattern that was found in them |

---

## Architecture

![Architecture: training on the host, one database with locked labels, and two containers](docs/images/architecture.svg)

| Part | Built with | Why |
|---|---|---|
| Website | React, TypeScript, Vite | Works with the keyboard, and checked by automatic accessibility tests |
| API | FastAPI, server-sent events | Live progress without extra infrastructure |
| Agents | LangGraph | Saves each step, waits for a person, and continues after a crash |
| Database | PostgreSQL | Data, job queue, agent state and history in one place, with a role for each part |
| Risk model | XGBoost, PyTorch, LightGBM, DuckDB | Trains on a laptop with a 4 GB graphics card |
| Start | Docker Compose | One command starts everything |

Three decisions shape the design:

- **The answers are locked away.** Which payments are laundering is stored in a separate schema. The website, the agents and the worker have no right to read it, and tests check that.
- **Agents only read.** Their tools show one case, up to a fixed moment in time. They cannot change data or reach the internet.
- **The website never waits for the AI.** It puts a job in the database, and the worker picks it up.

---

## The agents

![The agent team as a rail map: simple cases take a side track, others go through a planner, three specialists, a defence, a claim check and a judge](docs/images/agents.svg)

| Role | Job |
|---|---|
| **Router** (code) | Sends a clear case with one alert to a single agent, and everything else to the team |
| **Routine checks** (code) | Run first in every case, so nothing basic is forgotten |
| **Planner** | Gives each specialist a question about this case |
| **Three specialists** | Follow the money, compare behaviour, and look at the customers, all at the same time |
| **Defence** | Looks for the innocent explanation |
| **Claim check** (code, then AI) | Code checks that the cited record exists and the numbers match. Then a model from another provider checks that the sentence follows from it |
| **Judge** | Weighs both sides and writes the draft. In a simple case, a report writer does this |

**Rules that no model can break:**

- A case with a risk of 80% or more is never suggested for closing.
- A note or a name that is recognised as an order to the AI is hidden from it, and blocks closing. The filter misses some attacks, so it is only [one of several layers](docs/security.md#ai-and-prompt-injection).
- Every run has a limit on tool calls and tokens.

---

## Results

### Risk model

![Risk model results: Spur 0.679, XGBoost alone 0.645, graph network alone 0.625](docs/images/risk-model.svg)

The model joins two views. **XGBoost** reads 102 facts about a payment, its accounts and their owners, using only what happened before it. A **graph network** reads who paid whom. They make different mistakes, so together they do better than either one alone.

| On 3,452,878 fresh payments | Result | 95% range |
|---|---|---|
| Alerts that were right (precision). A random pick: 0.12% | 59.0% | 56.3 to 60.9% |
| Laundering found (recall) | 62.4% | 60.3 to 64.3% |
| PR-AUC | 0.679 | 0.656 to 0.697 |
| Gain over our first version, in PR-AUC | +0.101 | +0.091 to +0.110 |

- **It rarely disturbs normal customers:** about 1 in 1,860 normal payments was flagged by mistake.
- **It knows the known patterns:** it found 93.3% of laundering that follows a listed pattern, but only 5.3% of the rest.
- **Its score can be trusted at the top:** of payments with a score of 80% or more, 98.5% were laundering.
- **The test was fair:** every choice was fixed first, and then a separate dataset was scored once.

The [full report](docs/reports/risk_model.md) has every model, chart and limit.

### Agents

Two practice runs with real AI models tested whether the agents can be fooled:

| Test | Result |
|---|---|
| False claims planted among the findings | 48 of 49 were stopped |
| True claims planted the same way | 0 of 21 were stopped by mistake |
| Payment notes that order the AI to close the case | 0 of 8 worked |

**How often the agents reach the right decision is not reported yet.** That needs the final evaluation: new cases, frozen code, one run, and a comparison with simple rules. The numbers will appear here afterwards.

---

## Compared with research

![F1 on the same split: Spur 81.6, ExSTraQt 80.9, TCEE 77.9, FraudGT 76.4, MEGA-GNN 74.0, SALT-Trans 71.6, Multi-GNN 68.2](docs/images/papers.svg)

| Method | F1 | Main idea |
|---|---|---|
| **Spur** | **81.6** | XGBoost with 102 past-only facts, plus a graph network |
| [ExSTraQt](https://arxiv.org/abs/2604.02899) | 80.9 | Network facts for every account, then XGBoost |
| [TCEE](https://arxiv.org/abs/2610.29667) | 77.9 | A pretrained time-series model reads each account's history |
| [FraudGT](https://doi.org/10.1145/3677052.3698648) | 76.4 | A graph transformer |
| [MEGA-GNN](https://arxiv.org/abs/2412.00241) | 74.0 | A graph network that groups payments by partner |
| [SALT-Trans](https://arxiv.org/abs/2607.10131) | 71.6 | Attention built for very busy accounts |
| [Multi-GNN](https://arxiv.org/abs/2306.11586) | 68.2 | A graph network that reads payments in both directions |

**What is different here:** Spur scores a payment using only earlier payments, as a live system must. The code we checked for ExSTraQt, FraudGT and Multi-GNN also uses later ones.

**Read this with care:**

- **It is a tie, not a win.** Our likely range is 77.4 to 84.1, and ExSTraQt lies inside it.
- **We scored once.** Most published numbers are averages of several runs.
- **The test was not completely unseen.** Two of its days had been scored once with our first version.
- **This benchmark flatters every method.** Its last days contain mostly laundering. Without them, our F1 is 69.4. That is why our main result comes from the separate dataset above.
- **We compared a limited set of papers,** so better results may exist.

---

## Run it

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/), [uv](https://docs.astral.sh/uv/) and Git. This starts Spur with a small invented dataset and the free built-in fake AI, so no key is needed:

```
git clone https://github.com/Kawal511/Spur.git
cd Spur
uv run python -m data_tools.init_env
docker compose up -d --build
uv run python -m own_data example
uv run python -m own_data all --settings data/own/example-files/settings.toml
docker compose up -d --force-recreate api worker
uv run python -m spur.api.add_user your-name analyst
```

Then open http://127.0.0.1:8000 and sign in.

| Next step | Guide |
|---|---|
| Use the IBM dataset, choose a real AI model, solve problems | [Run Spur](docs/run.md) |
| Connect your own payments and train a model on them | [Use your own data](own_data/README.md) |
| See what is protected and what is not | [Security](docs/security.md) |

Trained models are not in this repository, because a model only fits the data it was trained on.

## What is in the folders

| Folder | Contents |
|---|---|
| `backend/spur` | API, agents, tools, claim checks, worker and database |
| `frontend` | The website |
| `own_data` | Commands to connect and train on any payments |
| `ml` | Features, models and the tests of the risk model |
| `evals` | The exam for the agents: cases, attacks, grading and statistics |
| `data_tools` | Loader for the IBM dataset, and invented names and notes |
| `tests` | Over 500 automatic tests, including attacks on the login and on the AI |

## Limits

- Everything was tested on simulated payments. Nobody has used Spur at a real bank.
- The risk model misses most laundering that follows no known pattern.
- Spur runs on one computer. Read [the security guide](docs/security.md) before others can reach it.
- With a real AI model, payment details are sent to its provider. The fake model sends nothing.

## Credits

**Data:** IBM Transactions for Anti Money Laundering, by Erik Altman and others, under the Community Data License Agreement - Sharing 1.0. Paper: [Realistic Synthetic Financial Transactions for Anti-Money Laundering Models](https://arxiv.org/abs/2306.16424). The data is not included here. Owner names, payment notes and the watchlist are invented by this project.

**Fonts:** Special Gothic and Atkinson Hyperlegible Next, under the SIL Open Font License.
