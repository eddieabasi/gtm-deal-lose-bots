# gtm-deal-lose-bots

Two GTM engineering agents on [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) and [xAI Grok](https://docs.x.ai/) through [`ChatXAI`](https://docs.langchain.com/oss/python/integrations/chat/xai). The Lose bot turns closed-lost notes into a weekly digest and a risk-signal store. The Deal bot reads that store and returns a similarity index, a stall check, MEDDICC gaps, missing stakeholders, and one next action. The index is not a win probability.

All sample deals, accounts, and people are fictional. The repo is meant to stay public, so it does not ship a CRM export.

## Why this is worth building

Closed-lost notes, call transcripts, and emails are where a buyer actually says no. In most CRMs that text stays on the deal. A weekly pass that turns it into a shared pattern — which segments, which competitors, which stages — gives RevOps and GTM leaders something they can take into a forecast review, an enablement session, or a product conversation.

The same rows go into a risk-signal store. A later live-deal copilot can then recognize a stall that looks like a loss the team has already taken, instead of scoring every deal from a blank page.

This repository is the engineering skeleton for that loop. It does not claim a measured lift. The figures a dry run prints are counts from the synthetic week, and the eval report is the deterministic baseline against the golden file in this repo.

## Architecture

```mermaid
flowchart LR
  subgraph ingest [Ingest]
    Synthetic[Synthetic CRM JSON]
    HubSpot[HubSpot adapter]
  end

  Synthetic --> Adapter[CRM adapter]
  HubSpot --> Adapter
  Adapter --> Lose[Lose bot StateGraph]
  Lose --> Extract[Extract loss reasons]
  Extract --> Cluster[Cluster by segment, competitor, and stage]
  Cluster --> Store[(Risk-signal store)]
  Cluster --> Digest[Weekly win-loss digest]
  Digest --> Slack[Slack Bolt or dry-run stdout]
  Lose -. interrupt before any CRM write .-> Adapter
  Store --> Deal[Deal bot stub]
  Adapter --> Deal
```

HubSpot is the first CRM behind the adapter. A later Salesforce adapter implements the same read and gated-write methods. The Lose bot does not import HubSpot types.

The Deal bot graph is wired now and intentionally unfinished:

| Node | Week 1 |
| --- | --- |
| `load_deal` | Loads the deal from state or the CRM adapter |
| `retrieve_risk_signals` | Reads the Lose bot store |
| `score_deal_risk` | Stub. `risk_score` stays null |
| `detect_stalled_deal` | Stub. `stalled` stays null |
| `review_meddicc` | Stub. MEDDICC gaps stay empty |
| `find_missing_stakeholders` | Stub |
| `next_best_action` | Stub |

MEDDICC here is metrics, economic buyer, decision criteria, decision process, identify pain, champion, and competition.

## Quickstart

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env
uv run gtm-generate --as-of 2026-12-05
uv run gtm-lose --as-of 2026-12-05 --dry-run
uv run gtm-eval
uv run gtm-deal --deal-id deal_open_price
```

`gtm-lose` prints a readable digest, then the Slack Block Kit payload under `--- slack block kit ---`. No `XAI_API_KEY` and no Slack token are required. Without a key, extraction uses the deterministic baseline in `gtm_agents/lose_bot/extract.py`. Set `XAI_API_KEY` and the default `GTM_EXTRACTOR=auto` switches that step to `ChatXAI`.

`gtm-eval` scores the baseline on `evals/golden/lost_deals.json` and exits non-zero if a labeled deal is missed. `gtm-eval --extractor llm` calls Grok and needs `XAI_API_KEY`.

The API serves a health check, a HubSpot webhook acknowledgement, and manual run endpoints:

```bash
uv run gtm-serve
```

- `GET /health` is a liveness check and does not touch the database
- `GET /ready` opens the risk-signal store and returns 503 when it cannot
- `POST /v1/webhooks/hubspot` validates a closed-lost property change and does not write back. Set `HUBSPOT_CLIENT_SECRET` before exposing it; without that secret the route accepts unsigned JSON
- `POST /v1/lose-bot/runs` runs the Lose bot in dry-run mode
- `POST /v1/lose-bot/resume` resumes a paused CRM write when write-back is enabled
- `POST /v1/deal-bot/runs` runs the Deal bot review

## Models

Checked on 5 December 2026 against the [xAI reasoning docs](https://docs.x.ai/developers/model-capabilities/text/reasoning) (page updated 25 November 2026):

| Model id | Role |
| --- | --- |
| `grok-4.7` | Default. Reasoning effort defaults to high. `none` is rejected. |
| `grok-4.3` | Cheaper option. Effort defaults to low and may be `none`. |

Set `XAI_MODEL` and, if you need to, `XAI_REASONING_EFFORT`. The same page also lists `grok-4.5` and `grok-4.6`. Unknown model ids are left to the API so a newer id does not require a code change. `langchain-xai` 1.4.1 sends `reasoning_effort` on the xAI request body.

Package floors locked in `uv.lock` after a PyPI check the same day: `langgraph` 1.2.25, `langchain` 1.5.2, `langchain-xai` 1.4.1, `langsmith` 0.16.8, `slack-bolt` 1.31.0.

## Embeddings

xAI's chat catalog does not list a standalone embeddings model that returns vectors for arbitrary text. Collections can index documents with `grok-embedding-small`, and that index stays inside xAI. The provider here is configurable:

- `EMBEDDING_PROVIDER=hash` (default) is a local hashing embedder. No key.
- `EMBEDDING_PROVIDER=openai` calls the OpenAI embeddings API with `OPENAI_API_KEY`.
- `EMBEDDING_PROVIDER=gemini` calls `gemini-embedding-2` with `GEMINI_API_KEY`. Set `EMBEDDING_DIMENSIONS=768`. Google accepts 128 to 3072. Stored vectors from the hash embedder are a different size, so the next lose run writes new ones.

Vectors are 64-dimensional by default so the pgvector column width stays stable. SQLite stores the same vectors as JSON and ranks them in process. `docker-compose.yml` starts Postgres with pgvector for a local `DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/gtm`. CI uses SQLite.

## CRM writes and Slack

CRM writes are off unless `CRM_WRITEBACK_ENABLED=true`. When a run is allowed to write, `crm_writeback` calls LangGraph `interrupt()` with the proposed properties and does not call the adapter until a resume payload sets `approved` to true. The flag is checked again after approval, so it has to stay on until the resume. A deal that fails to write is recorded and the rest continue; the run status is `written`, `partial`, or `error`. With write-back enabled, the CLI stores the pause in `data/checkpoints.sqlite` (or `CHECKPOINT_PATH`). Resume with `uv run gtm-lose --resume THREAD --approve` or `--reject`. Leave the path unset and the API keeps the pause in memory.

Slack delivery uses Slack Bolt. Message layout is the template in `docs/slack-messages.md`: header, scoreboard, one section per idea, quotes, then a context footer. Dry-run is the default and prints Block Kit to stdout, including Approve / Reject buttons when a write is paused. `SLACK_DRY_RUN=true` stays in force even if graph state asks to post. Posting from the CLI requires `SLACK_DRY_RUN=false`, `SLACK_BOT_TOKEN`, `SLACK_CHANNEL_ID`, and `uv run gtm-lose --no-dry-run`.

To talk to the bot in a workspace, create a Slack app from `slack/manifest.json` (Socket Mode, `chat:write`, `commands`). Then, in the app settings, create an app-level token with the `connections:write` scope. Install the app, invite it to a channel, and put `SLACK_BOT_TOKEN` (`xoxb-`) and `SLACK_APP_TOKEN` (`xapp-`) in the environment. `CHECKPOINT_PATH` must be set so a button can resume the write.

```bash
uv run gtm-generate --as-of 2026-12-05
uv run gtm-slack
```

In that channel:

- `/gtm-lose` posts the weekly digest. When `CRM_WRITEBACK_ENABLED=true`, it also posts Approve / Reject. The click replies in the thread and removes the buttons.
- `/gtm-deal deal_open_price` posts that deal's review. `/gtm-deal deal_open_dark` is the stalled sample.

A slash command replies in the channel where it was typed. `SLACK_DRY_RUN` still blocks `gtm-lose --no-dry-run`; it does not block a command you typed.

## Production guards

The HTTP API rejects `input_path` values that leave the working directory, rejects a request `database_url` that is not the server's own `DATABASE_URL`, and caps a run at 500 deals. A deal that fails validation or extraction is skipped and named on the run. Close dates are compared as calendar days, so a timestamp on the last day of the window still counts. If the risk-signal store errors, the digest is still composed and the run records `signals_written: 0`. HubSpot association lookups treat only HTTP 404 as an empty list. Transient HubSpot 429, 502, 503, and 504 responses are retried. Do not expose `/v1/webhooks/hubspot` without `HUBSPOT_CLIENT_SECRET`.

## Tracing and evals

`LANGSMITH_TRACING=true` plus `LANGSMITH_API_KEY` turns on LangSmith tracing. Left unset, tracing stays off and CI does not need a key.

The golden file is the lost slice of `generate_deals(seed=7)`. Labels are the reason each note was generated from. The baseline is a regression lock for that vocabulary, not a model benchmark. Run `gtm-eval` to print accuracy, macro F1, and per-reason precision and recall.

## Layout

```
gtm_agents/lose_bot/     Lose bot state, graph, extractor, clusters
gtm_agents/deal_bot/     Deal bot state, review rules, and graph
gtm_agents/crm/          CRM adapter, in-memory CRM, HubSpot client
gtm_agents/memory/       Risk-signal store (SQLite or Postgres + pgvector)
gtm_agents/synthetic/    Fictional deals, notes, emails, transcripts
gtm_agents/slack/        Block Kit digest, deal review, write-back buttons
gtm_agents/evals/        Metric harness
gtm_agents/api/          FastAPI app
evals/golden/            Labeled lost deals
langgraph.json           Lose and Deal graphs for a later Agent Server deploy
```

## Deploy

`Dockerfile` and `fly.toml` target Fly.io. Nothing in CI deploys. SQLite on a Fly machine is not durable; set `DATABASE_URL` to Postgres before you treat the store as real. Secrets go in `fly secrets set` (`XAI_API_KEY`, `SLACK_BOT_TOKEN`, `HUBSPOT_TOKEN`, `LANGSMITH_API_KEY`).

`langgraph.json` points both graphs at a uv project so a later move to LangSmith Deployment / Agent Server does not require a rewrite. The exported graphs are compiled without a checkpointer; the server injects one, which is what `interrupt()` needs.

## Roadmap

- **Week 2 is in the tree.** The Deal bot scores a live deal from stored losses, flags a stall after 14 quiet days, lists MEDDICC gaps and missing stakeholders, and picks one next action from those rules. Write-back approval can be resumed after a restart when `CHECKPOINT_PATH` is set. `gtm-slack` listens for the buttons.
- **Week 3.** Evals against Grok on messier notes, and a real HubSpot portal behind the existing adapter. Salesforce stays a second adapter, not a rewrite.

## Development

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run gtm-eval
```

Tests mock `ChatXAI` or use the baseline extractor. CI does not need an API key.
