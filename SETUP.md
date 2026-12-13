# Setup Guide

How to install and run the project on a development machine. There is no one-command setup for the whole stack: Docker runs
the databases, and the backend, frontend and batch jobs run directly on the machine.

- [Prerequisites](#prerequisites)
- [Install](#install)
- [Configure an environment](#configure-an-environment)
- [Databases](#databases)
- [Run](#run)
- [Process images](#process-images)
- [Troubleshooting](#troubleshooting)

Commands are run from the repository root unless a step says otherwise. Examples use the `metal` environment; `general` and
`it` work the same way. Ports are listed in [environments/Environments.md](./environments/Environments.md).

## Prerequisites

- **Python 3.11**
- **Node.js 22** and **pnpm**
- **Docker** for PostgreSQL with pgvector (or your own PostgreSQL, see [Databases](#databases))
- **Ollama**, optional: image descriptions, meme profiles and the reply search (`/reply`)
- **NVIDIA GPU**, optional: CUDA 13.2 (PyTorch `cu132` wheels) makes the batch jobs much faster
- **Tesseract** with Russian data, optional: better recognition of Russian meme text
- 16 GB of RAM recommended for the ML models

## Install

```sh
git clone https://github.com/wtain/memes.git
cd memes
git config core.hooksPath .githooks      # warns after a pull when dependency files changed
```

```bash
python -m venv .venv311                  # with Python 3.11
.venv311\Scripts\activate                # macOS/Linux: source .venv311/bin/activate

pip install -r requirements.txt          # backend and batch jobs
pip install -r requirements-cuda.txt     # optional: NVIDIA GPU
pip install -r requirements-dev.txt      # optional: tests and formatting

cd Frontend/memes-frontend
pnpm install
```

### Tesseract (optional)

Text is detected with EasyOCR; when Tesseract is available it reads the Russian text in each detected box, which handles bold
Cyrillic fonts better.

| System | Install |
|---|---|
| Windows (elevated PowerShell) | `winget install --id UB-Mannheim.TesseractOCR --override "/S /LANG=Russian"` |
| macOS | `brew install tesseract tesseract-lang` |
| Ubuntu/Debian | `sudo apt install tesseract-ocr tesseract-ocr-rus` |

`tesseract --list-langs` should include `rus`. If it does not, download
[`rus.traineddata`](https://github.com/tesseract-ocr/tessdata_best/raw/main/rus.traineddata) into Tesseract's `tessdata` folder.

### Ollama (optional)

Install it from https://ollama.com and `ollama pull` the models your jobs need; [docs/models.md](./docs/models.md) lists each
model and what uses it. Set `OLLAMA_HOST` if Ollama does not run on `127.0.0.1:11434`.

## Configure an environment

Each environment (`metal`, `general`, `it`) has a git-ignored secrets file, `environments/.env.<environment>`. Create it from
the template in [environments/Environments.md](./environments/Environments.md#building-environment). The backend, the
frontend and the batch jobs all read this one file, so nothing needs copying.

Tuning settings are tracked in `environments/settings.yaml` and `settings.<environment>.yaml`. `APP_ENV` in the secrets file
selects the environment; without it, `general` is used.

## Databases

`Storage/docker-compose.yaml` has one PostgreSQL service per environment (user and password `ocr`, database `ocrdb`):

| Environment | Service | Port |
|---|---|---|
| metal | `db` | 5432 |
| general | `common_memes_db` | 5434 |
| it | `it_memes_db` | 5436 |

```sh
docker compose -p storage -f Storage/docker-compose.yaml up -d --no-deps db
```

With your own PostgreSQL instead, create the database and run `CREATE EXTENSION vector;` in it as a superuser.

Then create the schema. Migrations read `DATABASE_URL` from the shell:

```powershell
# PowerShell
$env:DATABASE_URL = "postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb"
cd Storage; alembic upgrade head; cd ..
```

```bash
# macOS/Linux
(cd Storage && DATABASE_URL=postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb alembic upgrade head)
```

## Run

Backend (on Windows, set `WATCHFILES_FORCE_POLLING=1` first, or `--reload` does not work):

```bash
uvicorn Backend.app.main:app --reload --reload-dir Backend/app --env-file environments/.env.metal --port 8081 --host 0.0.0.0
```

The API is at http://localhost:8081, with Swagger UI at http://localhost:8081/docs.

Frontend:

```bash
cd Frontend/memes-frontend
pnpm dev          # metal, http://localhost:5173
pnpm dev-gen      # general, http://localhost:5174
pnpm dev-it       # it, http://localhost:5175
```

For access from a phone on Windows, see the firewall note in the [Readme](./Readme.md#windows-notes).

## Process images

Batch scripts need `DATABASE_URL` in the shell (as for migrations) and take `--env`. To fill an empty library, put image
files into the `BASE_PATH` directory and run:

```bash
python -m batch.extract_text_from_memes --env metal      # registers images and reads their text
python -m batch.build_image_embeddings --env metal       # visual similarity
python -m batch.rebuild_duplicates --env metal           # duplicate candidates, then clusters
python -m batch.build_tags_from_ocr --env metal          # tags (not for `it`, which has no vocabulary)
python -m batch.build_image_descriptions --env metal     # optional, needs Ollama
python -m batch.build_tags_from_descriptions --env metal # tags from the descriptions
```

On Windows, set `PYTHONIOENCODING=utf-8` when running batch scripts in a terminal.

- **Adding images later:** use the ingestion pipeline, which finds duplicates before images enter the library:
  [docs/runbooks/ingestion-pipeline.md](./docs/runbooks/ingestion-pipeline.md).
- **All other jobs**, their order and which can be started from `/admin/batches`: [docs/batches/](./docs/batches/README.md).

## Troubleshooting

| Problem | What to check |
|---|---|
| `DATABASE_URL is not set` | Batch scripts and migrations need it in the shell, not only in the secrets file |
| Cannot connect to the database | `docker ps` shows the service; the port matches the environment |
| `type "vector" does not exist` | Own PostgreSQL only: create the `vector` extension (see [Databases](#databases)) |
| Backend does not reload on Windows | `WATCHFILES_FORCE_POLLING=1` |
| `ModuleNotFoundError` | The virtual environment is active; `pip check`; reinstall from `requirements.txt` |
| `UnicodeEncodeError` from a batch script | `PYTHONIOENCODING=utf-8` |
| Images missing or 404 | `BASE_PATH` points at the image directory and is readable |
| CUDA out of memory | Run on the CPU: `CUDA_VISIBLE_DEVICES=-1` |
| Connection refused on port 11434 | Ollama is running (`ollama serve`) |

More debugging notes are in [CLAUDE.md](./CLAUDE.md#known-gotchas-debugging-notes). CI and releases:
[CICD.md](./CICD.md). API reference: [backend_api.md](./backend_api.md). Problems not covered here: open a
[GitHub issue](https://github.com/wtain/memes/issues).
