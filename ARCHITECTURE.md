# System Architecture

How the parts fit together and why. It deliberately leaves out lists that change often; those live in the pages linked at
the end.

## Overview

Images are enriched offline by batch jobs; the backend serves the pre-computed results; web and Android clients search,
browse and curate.

```
                  web app (React)          Android app
                         \                    /
                          FastAPI backend  ──────────── Ollama (reply search)
                          /            \
      PostgreSQL + pgvector            image files (BASE_PATH)
                          \            /
                          batch jobs  ──── CLIP, EasyOCR, sentence embeddings, Ollama
```

There are three independent environments (`metal`, `general`, `it`). Each runs the same code with its own database, image
directory and settings; they share nothing at runtime.

## Parts

| Path | What it is |
|---|---|
| `Backend/app/` | FastAPI: routers in `api/`, business logic in `services/`, backend queries in `repositories/` |
| `repository/` | Shared data access, used by the backend and batch jobs |
| `Storage/` | ORM models (`models.py`, the only place tables are defined), sessions, Alembic migrations |
| `batch/` | Offline jobs: ingestion, enrichment, duplicates, maintenance |
| `ai/` | Model wrappers: CLIP, sentence embeddings, Ollama, YOLOv8 |
| `rules/` | Tags from text |
| `taxonomy/`, `parse/`, `retrieval/` | Reply search: vocabulary, message parsing, ranking |
| `evaluation/` | Gold set and measurements for reply search |
| `Frontend/memes-frontend/` | React and Vite web app |
| `AndroidClient/` | Android app, including album sync into ingestion |
| `shared/schemas/` | JSON schemas; TypeScript, Kotlin and Python types are generated from them |
| `config/`, `environments/` | Settings loader and per-environment configuration |
| `sync/`, `deploy/` | Dev-to-prod data sync, prod and staging stacks |

The backend is layered **router → service → repository**. Simple reads skip the service layer. Repositories never commit;
the request's session does.

## How data flows

1. **Intake.** New images arrive in an inbox and go through ingestion in *bulks*: byte-identical copies are dropped, then
   near-duplicates are reviewed, then the rest are promoted to `active`. Phone and web uploads feed the same inbox.
   An image's lifecycle is in [docs/image-status.md](./docs/image-status.md).
2. **Enrichment.** Jobs add OCR text, CLIP vectors, descriptions, tags, concepts and meme profiles. Each signal is stored
   separately, so one can be rebuilt without the others. Jobs run by hand or from `/admin/batches`, which starts them as
   subprocesses; a small scheduler in the backend runs the few periodic ones.
3. **Serving.** The backend reads what the jobs wrote. Requests run no image models. The exception to "pre-computed" is text:
   reply search calls Ollama to parse and embed the message (it still answers without Ollama), and saving a meme profile by
   hand embeds its text.

### Why three kinds of signal

| Signal | Strength | Weakness |
|---|---|---|
| OCR text | Precise, nothing invented | Misses text it cannot read |
| Image embeddings | Finds visual similarity | Knows nothing about meaning beyond looks |
| LLM descriptions and profiles | Captures meaning | Can invent things, so they can be rejected or verified by a person |

No single signal is reliable alone, so features combine them. [docs/data-flow.md](./docs/data-flow.md) shows which signal
feeds which feature.

## Finding memes

| Way | How it works |
|---|---|
| Search (`GET /api/images`) | Lexical: the query is lemmatized and matched against tags, OCR text, notes and descriptions, then ranked by source, match quality, popularity and recency |
| Similar (`GET /api/images/{id}/similar`) | Vector distance over image, description or note embeddings |
| Reply search (`POST /api/meme-from-text/search`) | A model reads the pasted message into a structured profile, which is matched against each meme's profile |

## Dev and prod

The same backend code runs in both stages (`APP_STAGE`).

- **Dev** (the workstation) runs all batch jobs and review screens. It enforces no sign-in.
- **Prod** (a VPS, not deployed yet) serves readers. It runs no batch jobs or scheduler, checks a minimum role for each route
  and answers 404 for dev-only ones.

Data moves between them with `sync.*`, run on dev only: curated data is promoted to prod, and what readers create is pulled
back for review. See [docs/sync/](./docs/sync/overview.md).

## Design decisions

- **Batch processing instead of work in requests:** heavy models stay out of the serving path, resource use is predictable,
  and results can be refined later.
- **PostgreSQL with pgvector:** relations and vectors in one place, with transactions, at no extra service cost.
- **Local models (CLIP, EasyOCR, Ollama):** private data stays on the machine and there are no API costs.
- **Separate environments instead of one multi-tenant database:** vocabularies and tuning differ per collection.

Later decisions are recorded in [docs/adr/](./docs/adr/) and in the design specs under `docs/superpowers/specs/`.

## Where the detail is

| Question | Page |
|---|---|
| How do I run it? | [SETUP.md](./SETUP.md) |
| What does the API accept and return? | [backend_api.md](./backend_api.md) |
| What is each table for? | [docs/schema.md](./docs/schema.md) |
| Which batch jobs exist, in what order? | [docs/batches/](./docs/batches/README.md) |
| Which models are used? | [docs/models.md](./docs/models.md) |
| How is it monitored? | [docs/observability.md](./docs/observability.md) |
| How is it built and released? | [CICD.md](./CICD.md) |
| Conventions and known pitfalls | [CLAUDE.md](./CLAUDE.md) |
