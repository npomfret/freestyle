# Operations

Freestyle is a system for finding, recording, analysing, and maintaining a database of free or near-free datasets, databases, APIs, services, and related developer resources. It runs against a Postgres database with an Express API and a small React frontend for cataloging and search.

## Project Shape

- `src/` contains the TypeScript backend, data pipeline scripts, and maintenance jobs.
- `db/schema.sql` bootstraps the Postgres schema, including `pgvector` and trigram search support.
- `web/` contains the Vite/React frontend.

## Local Setup

The canonical database runs on the server (`fsd.snowmonkey.co.uk`). Day-to-day local development points at that server over an SSH tunnel — see [Remote DB tunnel](#remote-db-tunnel) below. **The tunnel must be running in a separate terminal before you start the backend or any DB-backed script (`npm run server`, `embed`, `discover`, `validity-check`, `repair`, `add-url`); nothing that talks to the database will work without it.** The CLI (`npm run search`) is the exception — it talks to the running API, not the database, so it only needs the server up. A local Docker Postgres is supported but rarely used; reach for it only for offline work or destructive experiments you don't want touching the real data.

1. Install dependencies in both app roots:
   - `npm install`
   - `cd web && npm install`
2. Copy `.env.example` to `.env` and configure the settings needed for your jobs
3. Start the SSH tunnel to the server DB with `npm run db:tunnel` in a separate terminal and leave it running, then point `DATABASE_URL` at it (see [Remote DB tunnel](#remote-db-tunnel)). The server and the pipeline scripts all assume the tunnel is already up. Only fall back to a local Postgres if you explicitly need one.
4. Set up an LLM provider (see LLM Providers below)
5. Generate embeddings (only when working against a local DB; the server DB already has them):
   - `npm run embed`
6. Start the backend:
   - `npm run server`
7. Start the frontend in another terminal:
   - `npm run dev:web`

`npm run dev` starts only the API server and Vite dev server. It does not start Docker Postgres or run migrations.

Defaults:

- API server: `http://localhost:3001`
- Frontend dev server: Vite default on `http://localhost:5173`
- Database URL (server via tunnel): `postgresql://freestyle:<server-password>@127.0.0.1:5543/freestyle`
- Database URL (local Docker, rarely used): `postgresql://freestyle:freestyle@localhost:5433/freestyle`

## Remote DB tunnel

This is the normal way to run the app locally — the database lives on the server, not on your machine.

- `npm run db:tunnel` opens an SSH tunnel from local `localhost:5543` to the server Postgres on `fsd.snowmonkey.co.uk`
- Leave that terminal open while running local scripts against the remote database
- Point `DATABASE_URL` at the tunnel, for example: `postgresql://freestyle:<server-password>@127.0.0.1:5543/freestyle`
- Optional overrides:
  - `SSH_TUNNEL_HOST` defaults to `root@fsd.snowmonkey.co.uk`
  - `SSH_TUNNEL_LOCAL_PORT` defaults to `5543`
  - `SSH_TUNNEL_REMOTE_HOST` defaults to `127.0.0.1`
  - `SSH_TUNNEL_REMOTE_PORT` defaults to `5543`

For the exact server bootstrap, restore, nginx handoff, and SSH tunnel steps, see [deploy.md](deploy.md).

## LLM providers and legacy configuration

The current application loads `.env` and reads environment variables. This is legacy behavior; the shared runtime configuration standard requires explicitly supplied, validated configuration files for new or changed configuration. Keep secrets out of source and logs.

`discover`, `repair`, and `validity-check` call the agent runner without a provider override. The runner selects `gemini` when `GEMINI_API_KEY` is set and `local` otherwise. `LLM_PROVIDER` in older examples is ignored; these jobs currently have no provider selection flag. `validity-check` invokes an LLM when diagnosing broken pages. Discovery web search may also use the Gemini API key independently.

- `gemini`: requires `GEMINI_API_KEY` and `GEMINI_MODEL`.
- `local`: requires `OPENAI_COMPATIBLE_URL` and `OPENAI_COMPATIBLE_MODEL`; the endpoint must implement the OpenAI-compatible chat API.
- `gemini-cli` and `ollama` exist as programmatic provider overrides, but the three job entry points above do not select them. Gemini CLI requires `GEMINI_MODELS` and an authenticated CLI; its exhausted-model fallback uses `OPENAI_COMPATIBLE_URL` and `OPENAI_COMPATIBLE_MODEL` when the URL is set, otherwise `OLLAMA_URL` and `OLLAMA_MODEL`. Ollama requires both of its settings.

See `.env.example` for the current legacy settings. `DATABASE_URL` selects the database; if absent, the current DB module defaults to local Postgres. `FREESTYLE_API_URL` selects the search CLI's API and defaults to the deployed server. `PORT` selects the API port.

## Important Run Targets

- `npm run embed` generates embeddings for resources and creates the vector index; optional env override example: `DATABASE_URL=postgresql://user:pass@localhost:5432/freestyle npm run embed`
- `npm run re-embed` re-embeds resources against the current local model; optional env override example: `DATABASE_URL=postgresql://user:pass@localhost:5432/freestyle npm run re-embed`
- `npm run server` starts the Express API and serves `web/dist` when it exists; examples: `PORT=4000 npm run server` or `PORT=4000 DATABASE_URL=postgresql://user:pass@localhost:5432/freestyle npm run server`
- `npm run dev:web` starts the Vite frontend in `web/`; extra Vite args can be forwarded, for example `npm run dev:web -- --host 0.0.0.0 --port 4173`
- `npm run build:web` builds the frontend for production
- API routes support optional markdown output with `?format=markdown`, `?format=md`, or `Accept: text/markdown`
- `GET /api/random` returns one random resource; optional filters: `kind`, `topic`, `source`, `region`
- `npm run search -- help` shows the CLI help text
- `npm run search -- search "your query"` runs a semantic search against the running API; example: `npm run search -- search "satellite imagery for agriculture" --limit 10`
- `npm run search -- random` returns one random resource from the running API; example: `npm run search -- random --kind api --markdown`
- The CLI hits the deployed server by default — no local setup required. Point `FREESTYLE_API_URL` at a local dev server if you want to test against uncommitted API changes (e.g. `FREESTYLE_API_URL=http://localhost:3001 npm run search -- random`).
- `npm run discover` runs the AI-assisted discovery flow and adds verified resources; examples: `npm run discover -- "free biodiversity datasets"`, `npm run discover -- --process-queue`, or `npm run discover -- --loop` to run continuously with auto-selected topics
- `npm run validity-check` checks resource URLs are still alive and attempts to repair broken ones; examples: `npm run validity-check -- 25`, `npm run validity-check -- --id 42`, `npm run validity-check -- --url https://example.com/api`
- `npm run validity-check:suspect` runs validity-check on only resources currently marked as suspect
- `npm run repair` re-indexes metadata for alive resources (name, description, topics, regions, analysis) using the LLM; examples: `npm run repair -- 25`, `npm run repair -- --id 42`
- `npm run repair:no-analysis` runs repair only on resources that have no analysis text yet
- `npm run repair:no-description` runs repair only on resources that have no description yet
- `npm run add-url -- <url>` runs the discovery agent on a specific URL you've found; example: `npm run add-url -- https://github.com/sportstimes/f1`. For GitHub organization URLs (e.g. `https://github.com/sportstimes`) it automatically fetches the repositories listing and queues all member repos for evaluation.

Notes:

- Docker Compose also supports `POSTGRES_PORT` and `POSTGRES_PASSWORD`, for example `POSTGRES_PORT=5434 docker compose up -d db`.
- `npm run embed` improves search quality; without embeddings the API falls back to text search.
- There is no single full-stack dev command yet, so backend and frontend are started separately.

## Debugging

Logs are written as newline-delimited JSON to `tmp/logs/`. Each process writes to a named file (`repair.log`, `discover.log`, `validity-check.log`, `server.log`). Previous runs are archived to `tmp/logs/archive/` with a timestamp suffix.

Tail a live run:

```
tail -f tmp/logs/repair.log | npx pino-pretty
# or without pino-pretty:
tail -f tmp/logs/repair.log
```

Common things to look for:

- `"all gemini models rate-limited, falling back to local LLM"` — the Gemini CLI provider exhausted its available models and selected the OpenAI-compatible fallback. Check the configured endpoint and model.
- `"ECONNREFUSED"` from a local provider — check that its configured endpoint is running and reachable.
- `"skipping — page appears broken (run validity-check first)"` — the fetch detected a redirect, 404, or empty page. Run `npm run validity-check` to mark those resources before repairing.
- `"repair failed"` with a stack trace — the agent crashed mid-turn. The `id` field identifies the resource; re-run with `npm run repair -- --id <id>` to retry it in isolation.
