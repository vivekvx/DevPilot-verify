# Agentrail — a verification gate for AI-generated code patches.

![Python](https://img.shields.io/badge/Python-3.11+-111111?style=flat&labelColor=0A0A0A)

## What it does

Agentrail accepts a patch from any source — an AI coding agent or a human — and runs it through a deterministic pipeline before it reaches a real system. It checks the patch's evidence, evaluates it against a policy-as-code layer, runs the project's tests, scores risk, and produces an approve or block decision. Every step of that pipeline is written to an immutable, hash-chained audit log. Nothing about the decision is inferred after the fact — the log is the record.

## Why it exists

Multiple AI coding agents (Cursor, Claude Code, Devin, and others) now write patches directly against real codebases. No independent layer verifies those patches before they land — each agent is judge of its own work. Agentrail sits in front of any of them and applies the same deterministic checks regardless of where the patch came from.

## Current status

Under active development. See PLAN.md for the build phases. Runs are now backed by an immutable, hash-chained audit log, and every patch is evaluated against a policy-as-code layer.

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) (needs an update for the patch-verification pivot).

## Quickstart

**Requirements:** Python 3.11+, Node.js 18+, [uv](https://github.com/astral-sh/uv).

### Backend

```bash
cd backend
cp .env.example .env
uv sync --extra dev
uv run uvicorn app.main:app --port 8000 --reload
```

Runs use in-memory state by default. To persist runs across restarts, set
`CHECKPOINT_ENABLED=true` and `POSTGRES_URL` in `.env` — this backs LangGraph
with `PostgresSaver` so a run can be resumed with `POST /api/runs/{run_id}/resume`
after a crash or restart. A local Postgres for development:

```bash
docker run -d -p 5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16
psql postgresql://localhost:5432/postgres -c "CREATE DATABASE agentrail_dev;"
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000).

> The app is minimal during the pivot. Phases in PLAN.md rebuild it around patch verification.

## Roadmap

See [PLAN.md](PLAN.md) for the build phases.
