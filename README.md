# Spur

**Multi-Agent AML Investigation Platform.** Every transaction leaves a trace.

Spur is a learning project. The goal is to turn raw transaction alerts into evidence-backed case files, with a human making every decision. It runs on synthetic data and makes no claim to catch real criminals.

Current state: the database, a risk model that raises alerts, AI agents that investigate a case until a person decides, and a website to work in are built. Simple cases go to one agent, the others to a team. The tools to evaluate the agents are built as well, but only small practice runs have been done. The final evaluation has not been run, so the quality of the agents is not known yet. See [the plan](docs/plan.md).

## Run it

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running) and [uv](https://docs.astral.sh/uv/). uv installs the Python packages the first time you run a command.

First time only, get the code and create local passwords:

```
git clone https://github.com/Kawal511/Spur.git
cd Spur
uv run python -m data_tools.init_env
```

Start the database, the website and the API:

```
docker compose up -d --build
```

Check it at http://127.0.0.1:8000/api/health.

## Load the data

Download `HI-Small_Trans.csv`, `HI-Small_accounts.csv` and `HI-Small_Patterns.txt` from [Kaggle](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml). Create the folder `data/raw`, put them in it, then run:

```
uv run python -m data_tools.load
uv run python -m data_tools.synthetic
```

Each takes about a minute on the development PC. Loading again clears the synthetic data, so run both.

## Train the risk model

This needs an NVIDIA graphics card for reasonable speed. The trained models are not in this repository.

```
uv run python -m ml.catalog
uv run --group gnn python -m ml.gnn
uv run --group gnn python -m ml.train
```

The final test uses a second dataset. Put `HI-Medium_Trans.csv`, `HI-Medium_accounts.csv` and `HI-Medium_Patterns.txt` from the same Kaggle page in `data/raw`, then run:

```
uv run python -m data_tools.medium
uv run python -m ml.catalog --root data/medium
uv run --group gnn python -m ml.evaluate
uv run --group gnn python -m ml.report
```

On 3.45 million simulated payments from a separate dataset that the models had never seen, 59.0% of alerts were laundering, and they covered 62.4% of all laundering. The [report](docs/reports/phase2_risk_model.md) has every comparison, the confidence intervals and the limits.

## Investigate cases

After the risk model has raised alerts, group them into cases and create your first user. It asks for a password.

```
uv run python -m spur.cases.build
uv run python -m spur.api.add_user your-name analyst
```

Then sign in at http://127.0.0.1:8000. The API below `/api` has its own help page at http://127.0.0.1:8000/api/docs. The roles are `analyst` (investigates and decides), `manager` (reads cases and history) and `admin` (manages users).

By default the agent uses the fake model. To use a real one, put your own key in `.env`, set `SPUR_LLM_PROVIDERS=groq` (or `groq,gemini`), and run `docker compose up -d`. If your `.env` is from an older version, run `uv run python -m data_tools.init_env` first to add the new settings.

## Website

You only need this to change the website, together with [Node.js](https://nodejs.org/) 22. This opens it at http://127.0.0.1:5173 and uses the API that is already running:

```
cd frontend
npm ci
npm run dev
```

After a change to the API, make its description and the types again, from the project folder:

```
uv run python -m spur.api.schema
npm --prefix frontend run types
```

Check it with `npm run check` and `npm test` in the `frontend` folder.

## Evaluate the agents

The evaluation works on its own copy of the database and can be stopped and continued at any time. [The plan](docs/plan.md) explains each step. Try it with the free fake model first by setting `SPUR_EVAL_PROVIDERS=fake` in `.env`:

```
uv run python -m evals.run database
uv run python -m evals.run create practice
uv run python -m evals.run go practice
uv run python -m evals.report practice
```

## Test

```
uv run pytest
```

The database must be running. Tests use a separate `spur_test` database. Checks on the full dataset are skipped if it is not loaded, and the graph model tests are skipped if PyTorch is not installed.

## Documents

| File | Contents |
|---|---|
| [walkthrough.md](docs/walkthrough.md) | The project in plain language |
| [plan.md](docs/plan.md) | Design and phases |
| [decisions.md](docs/decisions.md) | What was chosen, and why |
| [error.md](docs/error.md) | What went wrong, and how it was fixed |
| [phase2_risk_model.md](docs/reports/phase2_risk_model.md) | Risk model results and charts |
| [comparison.md](docs/comparison.md) | Our process and scores next to published methods |
| [experiments.md](docs/experiments.md) | Every modelling idea tried, and which won |
| [typologies.md](docs/typologies.md) | How money is laundered, and what our data can show |

## Data credit

Transactions: IBM Transactions for Anti Money Laundering (AML), by Erik Altman and others, under the Community Data License Agreement - Sharing 1.0. Paper: [Realistic Synthetic Financial Transactions for Anti-Money Laundering Models](https://arxiv.org/abs/2306.16424). The data is not included in this repository. Customer profiles, payment notes and the watchlist are fictional and generated by this project.
