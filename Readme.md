# Memes - AI-Powered Semantic Meme Search Engine

## CI Status

| Workflow | Status |
|----------|--------|
| Backend Tests | [![Backend Tests](https://github.com/wtain/memes/actions/workflows/backend-tests.yml/badge.svg)](https://github.com/wtain/memes/actions/workflows/backend-tests.yml) |
| Integration Tests and Coverage | [![Integration Tests](https://github.com/wtain/memes/actions/workflows/integration-tests.yml/badge.svg)](https://github.com/wtain/memes/actions/workflows/integration-tests.yml) |
| Backend Docker Build | [![Backend Docker Build](https://github.com/wtain/memes/actions/workflows/backend-docker.yml/badge.svg)](https://github.com/wtain/memes/actions/workflows/backend-docker.yml) |
| Frontend CI | [![Frontend CI](https://github.com/wtain/memes/actions/workflows/frontend-ci.yml/badge.svg)](https://github.com/wtain/memes/actions/workflows/frontend-ci.yml) |
| Frontend Release | [![Frontend Release](https://github.com/wtain/memes/actions/workflows/frontend-release.yml/badge.svg)](https://github.com/wtain/memes/actions/workflows/frontend-release.yml) |
| Android CI | [![Android CI](https://github.com/wtain/memes/actions/workflows/android-ci.yml/badge.svg)](https://github.com/wtain/memes/actions/workflows/android-ci.yml) |
| Android Release | [![Android Release](https://github.com/wtain/memes/actions/workflows/android-release.yml/badge.svg)](https://github.com/wtain/memes/actions/workflows/android-release.yml) |
| Release | [![Release](https://github.com/wtain/memes/actions/workflows/release.yml/badge.svg)](https://github.com/wtain/memes/actions/workflows/release.yml) |

A system for organizing, searching and understanding memes. Batch jobs enrich images offline (OCR, CLIP embeddings, LLM
descriptions, tags), a FastAPI backend serves the pre-computed results, and React and Android clients search and browse them.

## What it does

- **Search** by text, tags and visual similarity, or paste a message and get memes to reply with (`/reply`)
- **Enrich**: OCR (EN, ES, RU), CLIP embeddings, descriptions from a local Ollama model, rule-based tags and concepts
- **Curate**: near-duplicate review, new-image ingestion, cropping screenshots to the meme, multi-image comics
- **Trends**: entity mentions collected from news sources
- **Clients**: web app and Android app, including phone album sync into ingestion
- **Production stage** (no server deployed yet): invite-only Google sign-in with roles, optional guest access (view and search without an account, opened per environment), and dev-to-prod data sync

```
image files → batch jobs → PostgreSQL + pgvector → FastAPI backend → web and Android clients
```

## Quick start

Needs Python 3.11, Node.js 22 with pnpm, and Docker (PostgreSQL with pgvector). Full instructions: **[SETUP.md](./SETUP.md)**.

After cloning, activate the git hooks. The `post-merge` hook warns you when dependency files changed after a `git pull`:

```sh
git config core.hooksPath .githooks
```

```bash
# Databases (one per environment; there is no root-level compose file for the full stack)
cd Storage && docker-compose up -d && cd ..

# Python: backend and batch jobs
pip install -r requirements.txt
# NVIDIA GPU:  pip install -r requirements.txt -r requirements-cuda.txt
# Dev tools:   add -r requirements-dev.txt
```

```bash
# Backend, from the repo root
export WATCHFILES_FORCE_POLLING=1        # Windows cmd: set WATCHFILES_FORCE_POLLING=1
uvicorn Backend.app.main:app --reload --reload-dir Backend/app --env-file environments/.env.metal --port 8081 --host 0.0.0.0

# Frontend, in a new terminal
cd Frontend/memes-frontend
pnpm install
pnpm dev                                 # metal; dev-gen and dev-it for the others

# Batch jobs, from the repo root, with the environment's DATABASE_URL set in the shell
python -m batch.extract_text_from_memes --env metal    # registers images and reads their text
```

A backend-only install uses `Backend/requirements-backend.txt`, the same file the Docker image and CI use.

## Environments

Three independent environments, each with its own database, image directory and configuration:

| Environment | Content | Backend | Frontend |
|---|---|---|---|
| `metal` | Metal music culture | 8081 | 5173 |
| `general` | Broad internet culture | 8082 | 5174 |
| `it` | Software development culture | 8083 | 5175 |

Configuration is split by whether it can be committed:

- **Secrets:** `environments/.env.<environment>` (git-ignored): `DATABASE_URL`, `BASE_PATH`, API keys, LAN origins.
- **Tracked settings:** `environments/settings.yaml` plus `settings.<environment>.yaml`, picked up automatically from
  `APP_ENV`. Batch jobs also accept `--env <environment>`.

All ports, including the databases, are listed in [environments/Environments.md](./environments/Environments.md).

## Documentation

| Document | Content |
|---|---|
| [SETUP.md](./SETUP.md) | Installation and troubleshooting |
| [ARCHITECTURE.md](./ARCHITECTURE.md) | System design and data flow |
| [backend_api.md](./backend_api.md) | API reference |
| [docs/batches/](./docs/batches/README.md) | Batch jobs: inventory, execution model, execution order per use case |
| [docs/runbooks/ingestion-pipeline.md](./docs/runbooks/ingestion-pipeline.md) | Adding new images |
| [docs/schema.md](./docs/schema.md) | Database tables |
| [docs/sync/](./docs/sync/overview.md) | Dev-to-prod data sync |
| [CICD.md](./CICD.md) | CI pipelines, Docker builds, releases |
| [CLAUDE.md](./CLAUDE.md) | Conventions and gotchas, written for coding agents |

## Testing

```bash
cd Backend && pytest                                     # backend API
pytest tests/rules/                                      # rules engine
cd Frontend/memes-frontend && pnpm exec tsc -b && pnpm exec eslint . && pnpm exec vitest run
```

Run each Python test root as a separate `pytest` command. [CLAUDE.md](./CLAUDE.md) lists the other roots and why.

## Windows notes

Always set `WATCHFILES_FORCE_POLLING=1` for `--reload` to work.

**Reaching an environment from another device (phone, mobile app):** the Windows firewall blocks inbound connections to any
port without an allow rule, and only other devices are affected, so an environment can work on the workstation and time out
on the phone. The allow rule `Pet projects` must list every backend and frontend port. Update it from an **elevated**
PowerShell:

```powershell
Set-NetFirewallRule -DisplayName 'Pet projects' -LocalPort 5173,5174,5175,8081,8082,8083
```

To check what is allowed: `Get-NetFirewallRule -Enabled True -Direction Inbound | Get-NetFirewallPortFilter | Where-Object LocalPort -match '808|517'`.
If every port is allowed and one environment still fails, check the base URL configured in the app.

## Glossary

- **Meme:** an image carrying a humorous or cultural idea, often a visual template combined with cultural context.
- **Entity:** a real-world object that appears in images, such as a band or a celebrity.
- **Concept:** an abstract grouping of related entities, such as "Glam Metal" covering several bands.
- **Tag:** a readable category for navigation, such as `genre:metal`.
- **Embedding:** a vector representation of an image or text, used for similarity search.

## Ideas not built yet

A shared cache (such as Redis), an iOS client, and agent-based querying. Open work is in
[GitHub issues](https://github.com/wtain/memes/issues).
