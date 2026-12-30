# Spur

AML investigation platform, built in seven phases. Read `docs/plan.md` first.

## Working rules
- Brief the owner before each phase and wait for a go-ahead before building it.
- Record each decision in `docs/decisions.md` and each error in `docs/error.md` in the same change, in plain language, with a "Learn" line.
- Never invent metrics, dataset facts or results. Mark unknowns as unknown.
- Labels (`ground_truth` schema, `data/raw`, `data/restricted`) must never reach agents, prompts, logs, the API or the UI.
- Comments only at the start or end of a function unless one in the middle is essential. No emojis. Type hints everywhere.
- Ask before changing scope, the stack or a security rule.
- Commit messages are one short line, with no co-author or AI attribution. Push after good progress, once tests pass.

## Commands
- Start: `docker compose up -d --build`
- Load data: `uv run python -m data_tools.load`, then `uv run python -m data_tools.synthetic`
- Risk model, in order: `uv run python -m ml.catalog`, then `uv run --group gnn python -m` with `ml.gnn`, `ml.train`, `ml.evaluate`, `ml.report`. `ml.evaluate` also needs `data_tools.medium` and `ml.catalog --root data/medium`
- Cases: `uv run python -m spur.cases.build`, then `uv run python -m spur.api.add_user <name> analyst`
- Evaluation (D-060): `uv run python -m evals.run create practice`, then `evals.run go practice`, `evals.planted`, `evals.judge score`, `evals.report`. After the exam `final` is created, do not change agents, llm, tools, verification, `evals/plan.py` or `evals/attacks.py` until it is finished
- Website, in `frontend`: `npm run dev`, `npm run check`, `npm test`, `npm run build`. After an API change: `uv run python -m spur.api.schema`, then `npm --prefix frontend run types`
- Test: `uv run pytest` (set `SPUR_TEST_SUFFIX=_x` to run several at the same time)
- Lint: `uv run ruff check .` and `uv run ruff format .`

## Layout
- `backend/spur`: `api`, `cases` (grouping, decisions), `agents` (shared `base`, `single`, `team`, `router`, methods guide, ask-the-case, prompts), `tools` (read-only, one snapshot per case), `verification`, `llm` (client, fake model), `worker.py`, `db`
- `frontend`: React and TypeScript. `api/site.py` serves its build at `/` and the API below `/api`. `api/views.py` chooses the view for each piece of evidence by rules, never by AI (D-064)
- `data_tools`: loader and synthetic data, run on the host and never shipped in the API image
- `evals`: the exam (plan, runner, graders, AI judge, report). Uses the `spur_eval` database. Only `grade.py` reads labels
- `ml`: features, models, final test and report. HI-Small days 9 and 10 and HI-Medium days 9 and 10 have been used for final tests, so never tune on them (D-025, D-030, D-033)
- `docs/experiments.md`: every modelling idea tried. Add new ones there, including failures
- Database roles: `owner` (setup and loading), `app`, `agent`, `pipeline` (the only limited role that reads labels), `synth` (writes synthetic data, cannot read labels)
