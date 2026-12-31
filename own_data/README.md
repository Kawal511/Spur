# Use Spur with your own payments

Spur can read your payments from a CSV file, a Parquet file or a PostgreSQL database. It trains a risk model on them, turns the alerts into cases, and the agents and the website then work on your data. The repository contains the training code, not trained models, because a model only fits the data it was trained on.

Set Spur up first with [the run guide](../docs/run.md). Run all commands from the project folder.

## Try it with the example

This writes 24,480 invented payments with German-style dates, amounts and column names. Use a new database name, so that nothing you already have is touched. In `.env`, set `SPUR_DB_NAME=spur_example`, then run:

```
uv run python -m own_data example
uv run python -m own_data all --settings data/own/example-files/settings.toml
docker compose up -d
uv run python -m spur.api.add_user your-name analyst
```

The scores of the example are nearly perfect, because its laundering is easy to spot. They say nothing about real data.

## Connect your data

**1. Choose a database name.** Set `SPUR_DB_NAME` in `.env`, for example to `my_bank`. Spur creates the database if it does not exist. Users belong to a database, so you create them again in step 6.

**2. Write the settings.**

```
uv run python -m own_data start
```

Open `own_data/settings.toml` and enter the names of your columns. Git ignores this file.

| Setting | Needed? | What it is for |
|---|---|---|
| `time`, `from_account`, `to_account`, `amount` | Yes | The payment itself. Times need hours and minutes to be useful |
| `currency` | If not everything is in US dollars | Also add its rate under `[units_per_usd]` |
| `label` | To train a model | Payments that turned out to be laundering |
| `from_bank`, `to_bank`, `type`, `note` | No | Better evidence for the agents |
| `[accounts]` | No | Who owns which accounts. It links the accounts of one customer |
| `[watchlist]` | No | Names to compare owners with |

What you leave out is stored as unknown. Spur never guesses it.

**3. Check.** This reads everything and changes nothing:

```
uv run python -m own_data check
```

**4. Load, train and make the cases.**

```
uv run python -m own_data load
uv run python -m own_data train
uv run python -m own_data cases
```

Or run all three with `uv run python -m own_data all`. If the database already holds data, `load` stops. `--replace` deletes that data together with its cases, reports, decisions and history.

**5. Read the result** in `data/own/<name>/report.md`: how many alerts were right, and how much known laundering was found.

**6. Start the app and create a user.**

```
docker compose up -d --force-recreate setup api worker
uv run python -m spur.api.add_user your-name analyst
```

## Read from a PostgreSQL database

Put the address in `.env` as `SPUR_SOURCE_URL=postgresql://user:password@host:5432/name`, and give a `query` in place of `file` in the settings. The session is read-only. Use a database user that can only read, to be safe. For other databases, export a CSV or Parquet file.

## How the model is trained and tested

Payments are split by time, so the model never learns from the future:

| Share of payments, oldest first | Used for |
|---|---|
| First 10% | History only |
| 10 to 60% | Training XGBoost and LightGBM |
| 60 to 70% | Deciding when to stop training |
| 70 to 80% | Choosing the model and the alert limit |
| Last 20% | One test, after every choice is made |

- Training needs at least 30 known laundering payments in the training part, 5 for stopping, 10 for choosing and 10 for the test. With less, fixed rules make the alerts, and the website says that the score is not a chance of laundering.
- Alerts are made only for the last 30%, which the model was not trained on.
- The agents also use your data's own numbers: how often past cases with such a score were laundering. If that is not known, they never close a case just because its score is low.
- The graph network of the main model is not used here. It needs a graphics card, and its settings were chosen for the IBM data.

## Before you use real customer data

- **AI models:** with a real model, payment details, owner names and notes are sent to its provider. Check your contract and the law first. Free plans may allow the provider to use what you send. With `SPUR_LLM_PROVIDERS=fake`, nothing leaves your computer.
- **Files:** `data/` holds copies of your payments and labels in readable form. Protect that folder and delete it when you no longer need it.
- **Models:** only use model files that you trained yourself. A crafted file from someone else can harm the computer that opens it.
- **Limits:** the data may cover almost four years at most, and must fit in the computer's memory. Nobody has tested Spur with the data of a real bank.
- Read [the security guide](../docs/security.md).

## When something is refused

| Message | What to do |
|---|---|
| no column named ... | Compare the names in the settings with the list in the message |
| a time that cannot be read | Set `time_format`, for example `"%d/%m/%Y %H:%M"` |
| an amount that cannot be read | Set `decimal_comma = true` for amounts like 1.234,50 |
| Add how many units make one US dollar | Add the currency under `[units_per_usd]` |
| accounts are listed more than once | Keep one row per account in the accounts file |
| Give both from_bank and to_bank, or neither | The same account number exists at two banks |
