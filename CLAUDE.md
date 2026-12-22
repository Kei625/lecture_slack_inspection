# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

When this file and the code disagree, the code wins. For detection, the source of truth is `lambda/app_inspect/services/violation_detector.py`; for evaluation, `evals/README.md`; for infrastructure, `infra/stacks/infra_stack.py`.

## Overview

Slack post compliance inspection bot for the UTokyo Matsuo-Iwasawa Lab. Six AWS Lambda functions (Python 3.12, Docker images) deployed via AWS CDK. Slack events trigger `app_inspect`, which judges the post with an LLM against the prohibited-conduct articles (`lambda/common/data/articles.json`, 31 articles, plus per-workspace local rules); `app_alert` handles admin approve/dismiss buttons; `app_remind` runs on a schedule; `app_batch` (past-message bulk scan) is invoked manually; `app_oauth` handles workspace installation; `app_admin` maintains the OAuth team allowlist.

## Commands

### Python environment (uv)

Local development uses [uv](https://docs.astral.sh/uv/) in project mode: `pyproject.toml` and `uv.lock` are the source of truth for the root `.venv`, and `.python-version` pins 3.12. `pyproject.toml` declares the Lambda runtime deps, the `dev` group (pytest, pytest-mock, jsonschema) and the `eval` group (pyyaml); `uv sync` installs both groups by default, and `[tool.uv] constraint-dependencies` pins transitive deps to the same versions as `requirements.txt`. The pinned `requirements*.txt` files stay, because `lambda/Dockerfile` and the CI workflows install them with `pip` and never read `uv.lock`.

| Environment | Python | Installs | Used for |
|---|---|---|---|
| `.venv/` (repository root) | 3.12 (same as the Lambda runtime) | `uv sync` (`pyproject.toml` + `uv.lock`) | pytest, promptfoo evaluation (`PROMPTFOO_PYTHON`), local scripts |
| `infra/.venv/` | 3.12 | `uv pip install -r infra/requirements.txt` (not part of the uv project) | CDK (`cdk.json` runs `python app.py`) |

Both are gitignored (`.venv/`).

```bash
uv sync                    # creates/updates .venv to match uv.lock exactly
bash scripts/check_env.sh  # optional: checks tools, .venv vs uv.lock, tests, AWS/Bedrock
```

- Do not run bare `pip install`; it can target a different interpreter. Use `uv sync` and `uv run <command>` (it syncs `.venv` with `uv.lock` before running). Do not `uv pip install` into the root `.venv`: the next `uv sync` removes anything that is not in `uv.lock`.
- `uv run` from any subdirectory, including `infra/`, finds the root `pyproject.toml` and uses the root `.venv`. For CDK, activate `infra/.venv` instead (see "Infrastructure").
- When adding a dependency, keep three files in step with the same pinned version: `pyproject.toml` + `uv.lock` (`uv add <pkg>==<ver>` for runtime deps, `uv add --group dev <pkg>==<ver>` for test-only deps), `requirements.txt` (CI's pytest; it is a full pin list, so add new transitive deps too, and mirror them in `constraint-dependencies`), and, if Lambda code imports it at runtime, `lambda/requirements.txt` (the Docker image). `uv lock --check` verifies that `uv.lock` matches `pyproject.toml`.

### Tests (from the repository root)
```bash
uv run pytest tests/                                      # all tests
uv run pytest tests/unit/test_app_inspect.py              # single test file
uv run pytest tests/unit/test_app_inspect.py::test_name   # single test

# Same Python (3.13) and same deps (requirements.txt, not uv.lock) as CI, in a throwaway environment
uv run --no-project --isolated --python 3.13 --with-requirements requirements.txt pytest tests/ -q
```

### Detection evaluation (see `evals/README.md` for the full procedure and metrics)
```bash
cd evals && npm install && cd ..                          # promptfoo is pinned in evals/package.json
cd evals/promptfoo
export PROMPTFOO_PYTHON="$(cd ../.. && pwd)/.venv/bin/python"
export PROMPTFOO_DISABLE_TELEMETRY=1
uv run python load_dataset.py <path>/eval_posts.jsonl     # → datasets/testcases.yaml (gitignored)
npx promptfoo eval --no-cache -o output/results.json
uv run python summarize.py output/results.json --csv output/summary.csv
```
`promptfooconfig.yml` lives in `evals/promptfoo/`, so `npx promptfoo eval` must run there (or use `npm run eval` from `evals/`). promptfoo starts `provider.py` with `PROMPTFOO_PYTHON`, which must be the root `.venv` interpreter. The dataset is distributed separately and is never committed; `evals/promptfoo/datasets/` and `evals/promptfoo/output/` are gitignored because results contain post text. Never use `--share`.

### Infrastructure (from `infra/`)
```bash
uv venv --python 3.12 .venv
uv pip install -r requirements.txt
source .venv/bin/activate                                 # cdk.json runs `python app.py`, so this venv must be first on PATH
npx aws-cdk@2 synth
npx aws-cdk@2 diff
npx aws-cdk@2 deploy
deactivate
```
The team standardizes on `npx aws-cdk@2` (see `infra/README.md`). `infra/tests/` is out of date (it still expects 2 Lambdas and the old SSM parameter names) and fails; CI does not run it — `cdk-synth.yml` runs `npx aws-cdk@2 synth` instead. Production deploys go through the manual `deploy.yml` workflow (`workflow_dispatch`).

**Python versions differ by context:** Lambda runtime 3.12 (`lambda/Dockerfile`), pytest CI 3.13 (`test_lambda.yml`), CDK workflows 3.11 (`cdk-synth.yml`, `deploy.yml`). Local environments use 3.12 (`.python-version`; `pyproject.toml` allows `>=3.12,<3.14`); check CI compatibility with the `--no-project --isolated --python 3.13` command above.

## Architecture

### Lambda functions

| Function | Trigger | Entry point |
|---|---|---|
| `app_inspect` | `POST /slack/events` | `app_inspect.handler.lambda_handler` |
| `app_alert` | `POST /slack/interactions` | `app_alert.handler.lambda_handler` |
| `app_remind` | EventBridge schedule (`RemindScheduleMinutes`, default 5) | `app_remind.handler.lambda_handler` |
| `app_batch` | Manual `aws lambda invoke` with `{team_id, channel_id, oldest?, latest?, dry_run?}` | `app_batch.handler.lambda_handler` |
| `app_oauth` | `GET /slack/oauth/start`, `GET /slack/oauth/callback` | `app_oauth.handler.lambda_handler` |
| `app_admin` | `POST /admin/oauth-allowlist` (IAM / SigV4 auth) | `app_admin.handler.lambda_handler` |

All functions share a single Dockerfile (`lambda/Dockerfile`) but each image excludes the other apps' directories at CDK build time (see `infra/stacks/infra_stack.py`). The `app_batch` image keeps `app_inspect` because it reuses its detector.

### Violation detection (`app_inspect`)

`handler.py` → `services/inspection_flow.py` → `services/moderation.py` → `services/violation_detector.py`

`ViolationDetector.detect()` always passes every article (`common/data/articles.json` plus any per-workspace `extra_articles`) to the model. How it judges depends on `DETECTION_MODE`:

| Mode | Method label | Flow | Prompts (`services/data/prompts/`) | Warn rule |
|---|---|---|---|---|
| `decisions` (current production) | `Decisions` | `_judge_by_decisions`: OpenAI Decisions API returns P(warn) and per-article probabilities; top 3 articles → `_choose_article` (Chat Completions) picks one | `judge_decision.txt`, `article_guide.txt`, `judge_article.txt` | P(warn) ≥ 0.5 (`DECISION_WARN_THRESHOLD`) |
| ↳ fallback | `LLM-fallback` | Any exception in the Decisions path falls back to `_judge_by_chat_pipeline` (route B) | (as `luna`) | (as `luna`) |
| `luna` (route B) | `Luna` | `_judge_by_chat_pipeline`: one Chat Completions call with a strict JSON schema `{decision: warn/safe, candidates: [article ids], reason}`; on `warn`, `_choose_article` picks one of up to 3 candidates | `judge_decision.txt`, `article_guide.txt`, `judge_decision_chat_output.txt`, then `judge_article.txt` | `decision == "warn"` (confidence fixed at 0.8 / 0.2) |
| `llm_score` (old) | `LLM` | `_judge_by_llm`: one call returning `violation_score` 0–100 | `judge_violation.txt`, `judge_violation.response_format.json` | score ≥ 51 |
| `auto` (default) | — | Resolves to `llm_score` if the judge model starts with `gpt-4o-mini`, otherwise `decisions` | — | — |

Editing `judge_violation.txt` affects only `llm_score`. For `decisions` / `luna`, edit `judge_decision*.txt`, `article_guide.txt` and `judge_article.txt`.

The detector touches its client only through `client.chat.completions.create(model=..., messages=..., response_format=...)` (reading `resp.choices[0].message.content`) and, for the Decisions API, `client.api_key`. The Decisions API model is hardcoded as `DECISIONS_MODEL = "gpt-6-luna"` with a 10-second timeout; the chat model comes from `OPENAI_MODEL`.

Failures do not raise: if the judging stage fails, the detector returns `is_violation=False` with a reason starting `LLM判定エラー` (ISS-01). `evals/promptfoo/harness.py` relies on that prefix to count judging failures separately from misses.

`moderation.py` maps confidence to severity (≥ 0.8 high, ≥ 0.5 medium, otherwise low), and `inspection_flow.handle_new_message` alerts only when severity ≥ `MIN_SEVERITY_TO_ALERT` (CDK default `low`).

**CDK defaults pitfall:** `infra_stack.py` defaults to `OpenAIModel=gpt-4o-mini` and `DetectionMode=auto`, which resolves to the old `llm_score` mode. `deploy.yml` passes `OpenAIModel` from repository variables but not `DetectionMode`. `app_batch` gets no `OPENAI_MODEL` from CDK and its config defaults to `gpt-4o-mini`, so it still runs `llm_score` (ISS-07).

The old **RAG** (top-3 article retrieval via embeddings) and the **NG-word fast-path** (`services/data/ng_patterns.json`) were both **removed** (commit `0f1147d`, 2026-05-18). `ng_patterns.json` is dead and `text-embedding-*` is no longer used; read the `violation_detector.py` module docstring before reintroducing either.

**Per-workspace local rules:** `handler._build_moderation_executor` calls `notion.query_workspace_page_id(team_id)` → `notion.query_workspace_local_rules(page_id)` to fetch workspace-specific articles from the Notion 条文マスタ DB (filtered by the `workspace` relation column + `有効=True`), and passes them as `extra_articles`. A fetch failure is logged and the base rule set is still judged. Local rules are read from the first response page only (ISS-28).

`USE_MOCK_OPENAI=true` short-circuits detection with a mock that flags any text containing `違反` (in `handler.py`, not a separate detector module).

For edited messages, `services/violation_transition.py` decides the state machine action (`create_new_violation`, `reply_still_violation`, `close_by_edit`, `no_action`) based on the existing Notion record's `対応ステータス`.

Posts by users whose Slack `real_name` contains `松尾研` are skipped (staff are not monitored). This check does not apply to edit events (ISS-26).

### Secrets / config

Two config sources, distinguished in each app's `services/config.py`:
- **Secrets** (Slack signing secret, OpenAI key, Notion key) come from AWS SSM Parameter Store via `common/secret_manager.py`, read by name (env var `FOO_PARAM_NAME` holds the SSM parameter path); values are cached in-process.
- **Plain env vars** (set by CDK in `infra_stack.py`): `OPENAI_MODEL`, `DETECTION_MODE`, `NOTION_DB_ID`, `NOTION_ARTICLES_DB_ID` (条文マスタ), `NOTION_WS_LIST_DB_ID` (workspace list), `NOTION_TEMPLATE_DB_ID` (warning-message templates, `common/template_manager.py`), `NOTION_HEALTH_DB_ID` (per-Lambda run status, `common/health.py`), `MIN_SEVERITY_TO_ALERT`, `USE_MOCK_OPENAI`.

Per-workspace tokens are read at request time from `SLACK_INSTALLATION_PARAM_PREFIX/<team_id>/bot_token` and `.../<team_id>/alert_channel_id` — `load_config(team_id)` requires both or raises.

### Notion integration

`common/notion_client.py` owns the Notion API calls for three DBs: the **violations** DB (`NOTION_DB_ID`, where records are written), the **条文マスタ / articles** DB (`NOTION_ARTICLES_DB_ID`, source of per-workspace local rules and article display names), and the **workspace list** DB (`NOTION_WS_LIST_DB_ID`, maps `team_id` → workspace page). Construct it with all three IDs (see `handler.py`) — a `NotionClient` built without `articles_db_id`/`ws_list_db_id` silently disables the workspace filter (the bug fixed in `890360f`, 2026-05-24). Warning-message templates (`NOTION_TEMPLATE_DB_ID`) are read by `common/template_manager.py`, and per-Lambda health rows (`NOTION_HEALTH_DB_ID`) are written by `common/health.py`.

Violation-record key properties: `Message_TS` (dedup key), `対応ステータス` (status lifecycle), `通知チャンネルID`/`通知メッセージTS` (admin Slack thread back-reference for edit-flow replies).

Status lifecycle: `未対応` → `警告済み` → `期限超過` → `再警告済み` → `対応終了` (or `対応不要` when an admin dismisses it).

### Test setup

`tests/conftest.py` injects all required env vars via an `autouse` fixture and provides `mock_external_services` (mocks SignatureVerifier, WebClient, OpenAI, NotionClient, secret_manager). The `lambda/` directory is added to `sys.path` so handlers import directly. Contract fixtures live in `contracts/fixtures/`.

`tests/repro/` holds characterization tests that pin the **current** behavior of known issues in `docs/requirements/issues.md` (e.g. `test_iss01_*` asserts that a judging failure becomes `is_violation=False`). When you fix an issue, update the matching repro test's expectations in the same change.

## Known issues

`docs/requirements/issues.md` lists ISS-01..34 with severity, status and evidence (detection failures treated as non-violations, no retry/timeout handling for OpenAI, Slack 3-second ack, Notion and OpenAI rate limits, etc.). Check it before changing detection, retries or scaling behavior.

## Key files

- `lambda/app_inspect/services/violation_detector.py` — detection modes (read its module docstring before changing detection)
- `lambda/app_inspect/services/data/prompts/` — `judge_decision.txt`, `judge_decision_chat_output.txt`, `article_guide.txt`, `judge_article.txt` (current modes); `judge_violation.txt` (old `llm_score` only)
- `lambda/common/data/articles.json` — the 31 prohibited-conduct articles
- `lambda/app_inspect/services/moderation.py` — detector call and confidence → severity mapping
- `lambda/app_inspect/services/violation_transition.py` — edit-event state machine
- `lambda/app_inspect/services/inspection_flow.py` — orchestrates new vs edited message flows
- `lambda/app_alert/services/actions.py` — approve/dismiss/rewarn/close button handlers
- `lambda/common/notion_client.py` — Notion DB operations
- `lambda/common/secret_manager.py` — SSM Parameter Store access with in-process cache
- `lambda/common/observability.py` — structured logging and CloudWatch metrics
- `evals/README.md`, `evals/promptfoo/harness.py` — evaluation procedure, metrics, retries and prices
- `docs/requirements/issues.md` — known issues
- `docs/notion_db_schema.md` — authoritative Notion DB schema reference
- `infra/stacks/infra_stack.py` — all CDK resources (API GW, Lambdas, IAM, EventBridge)

## Fork-specific rules (AI Engineering course 2026, PJT04)

This repository is a personal fork used for the final project PJT04 (detection accuracy and multilingual support). The plan, phases, overfitting rules and target metrics are in `docs/final_project/development_policy.md`; read it before starting a phase or choosing an improvement.

- **Never push to, or open pull requests against, `matsuolab/lecture_slack_inspection` (`upstream`).** Push only to `origin` (the fork). The `upstream` remote is fetch-only: its push URL is set to `no_push`, so `git push upstream` fails. In a fresh clone, set this up with `git remote set-url --push upstream no_push` (`git remote -v` must show `upstream no_push (push)`).
- Development is on macOS with uv (see "Python environment (uv)"). Use `uv sync` / `uv run` / `uv add` (and `uv pip` only for `infra/.venv`), never bare `pip`. Local environment variables (AWS profile and region, Bedrock model IDs, `DETECTION_MODE`, `PROMPTFOO_PYTHON`) are set in `.envrc` (direnv), which is gitignored; never put keys or tokens in it.
- Run LLM judging on Amazon Bedrock (Amazon Nova Micro / Lite) in the course AWS environment. Keep the existing OpenAI modes working; add new modes or providers instead of replacing them, because existing tests mock the OpenAI client.
- Compare every change against the Bedrock baseline with the same dataset and the same metrics (`summarize.py`), reported per language. Never trade more misses (lower recall) for fewer false positives.
- Never commit the evaluation dataset, evaluation outputs, API keys, tokens, `.env*` files or real Slack posts.
- Treat source data as read-only: the distributed evaluation dataset and its ground-truth labels, real Slack posts, Notion violation records, and CloudWatch log exports. Never overwrite, delete, move or rename the originals. Before running a command or script, check that its output path does not overlap with them.
- Write converted evaluation data and evaluation results only to the locations given in the evaluation procedure (`evals/README.md`). When a saved baseline is in use, give the new run a different output path so that the baseline is not overwritten.
- Keep `pytest tests/` passing and add tests for any changed detection logic.
- One purpose per commit, with a message that says what changed.