# Run Spur

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running), [uv](https://docs.astral.sh/uv/) and Git. uv installs Python and the packages the first time you run a command. Run every command from the project folder.

## 1. Install

```
git clone https://github.com/Kawal511/Spur.git
cd Spur
uv run python -m data_tools.init_env
docker compose up -d --build
```

The third command creates `.env` with random passwords for the database. Never share that file. Check that http://127.0.0.1:8000/api/health says `ok`.

## 2. Bring data

Choose one:

- **Your own payments, or a small example:** follow [the own data guide](../own_data/README.md). It loads the data, trains a model and makes the cases.
- **The IBM dataset:** follow the next section. It is large, and training needs an NVIDIA graphics card for reasonable speed.

### The IBM dataset

Download `HI-Small_Trans.csv`, `HI-Small_accounts.csv` and `HI-Small_Patterns.txt` from [Kaggle](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml) into `data/raw`. For the test, also download the three `HI-Medium` files. Then run, in this order:

```
uv run python -m data_tools.load
uv run python -m data_tools.synthetic
uv run python -m data_tools.medium
uv run python -m ml.catalog
uv run python -m ml.catalog --root data/medium
uv run --group gnn python -m ml.gnn
uv run --group gnn python -m ml.train
uv run --group gnn python -m ml.evaluate
uv run --group gnn python -m ml.report
uv run python -m spur.cases.build
```

## 3. Create a user and sign in

```
uv run python -m spur.api.add_user your-name analyst
```

It asks for a password of at least 12 characters. Then open http://127.0.0.1:8000. The roles are:

| Role | May do |
|---|---|
| `analyst` | Investigate cases, ask questions, decide |
| `manager` | Read cases and history |
| `admin` | Manage people. Cannot see cases |

Everyone can change their own password on the Account page. If somebody forgot theirs: `uv run python -m spur.api.set_password their-name`.

## 4. Choose the AI model

`SPUR_LLM_PROVIDERS` in `.env` decides who writes the reports:

| Value | Meaning |
|---|---|
| `fake` | The default. Free, works offline, follows fixed rules. Good for trying things out |
| `groq` or `gemini` | A real model. Put your key in `SPUR_GROQ_API_KEY` or `SPUR_GEMINI_API_KEY` |
| `groq,gemini` | One writes and the other checks. If one reaches its limit, the other takes over |

After a change in `.env`, run `docker compose up -d`.

## Every day

| Task | Command |
|---|---|
| Start | `docker compose up -d` |
| Stop, and keep everything | `docker compose stop` |
| Update to a new version | `git pull`, `uv run python -m data_tools.init_env`, `docker compose up -d --build` |
| Read the messages of the agents | `docker compose logs worker` |

`docker compose down -v` deletes the database with all cases and users.

## Change the code

| Task | Command |
|---|---|
| All tests | `uv run pytest` |
| Style check | `uv run ruff check .` |
| Website while you change it, with [Node.js](https://nodejs.org/) 22 | In `frontend`: `npm ci`, then `npm run dev` |
| Website tests | In `frontend`: `npm run check`, then `npm test` |
| After a change to the API | `uv run python -m spur.api.schema`, then `npm --prefix frontend run types` |
| Pictures of the README | `uv run --with brotli --with uharfbuzz python docs/images/draw.py`, after `npm ci` in `frontend` |
| Help page of the API at `/api/docs` | Set `SPUR_API_DOCS=true` in `.env`, then `docker compose up -d` |

## Evaluate the agents

The evaluation uses its own copy of the database and can be stopped and continued. Set `SPUR_EVAL_PROVIDERS=fake` in `.env` to try it for free:

```
uv run python -m evals.run database
uv run python -m evals.run create practice
uv run python -m evals.run go practice
uv run python -m evals.report practice
```

## If something does not work

| Problem | What to do |
|---|---|
| The page does not open | Check that Docker Desktop is running, then `docker compose ps` |
| "Invalid host header" | Add the name you use to `SPUR_ALLOWED_HOSTS` in `.env` |
| Too many wrong passwords | Wait 15 minutes |
| There are no cases | Finish step 2. The last command makes the cases |
| An investigation waits | The AI model has reached its limit. Spur continues by itself |
| Signing in works but you are signed out at once | Cookies need HTTPS or 127.0.0.1. Do not switch this off on a public address |
