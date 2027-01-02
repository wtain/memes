# sync: H10 requires the same relevant code, not the same commit

Status: done

Issue: https://github.com/wtain/memes/issues/328

## Intent

H10 refused a sync unless the dev `HEAD` equalled prod's `memes.revision`, so a merge touching only docs, tests, the
frontend or Android forced a new release. The check exists so that dev pushes data from the same code, taxonomy and
tracked settings that prod runs. It must keep that.

## Rule

H10 passes (besides the unchanged `alembic_version` comparison) when no relevant path differs between `memes.revision`
and `HEAD`, and no relevant path has an uncommitted or untracked file. `sync.verify` check D1 uses the same rule, or a
`sync.run` would pass H10, write its data and then fail the closing verify.

Relevant paths: the `COPY` / `ADD` sources of `Dockerfile.backend` and `Dockerfile.migrate` (read at run time), plus
`sync/`, `Storage/`, the two Dockerfiles and their ignore files; markdown under `environments/` excluded.
`sync/code_match.py` is the single implementation.

## Owner decisions

| Question | Decision |
|---|---|
| Batch code outside the images (`batch/`, `batch/data/tagging/`) | Not relevant: prod never runs it, and schema and taxonomy are still compared |
| `environments/` | Compared as files: a dev-only setting change still needs a release |
| Uncommitted edits in relevant paths | Refused (new, stricter than before) |
| Must `memes.revision` be an ancestor of `HEAD` | No: identical relevant files is what matters |

## Approaches

* **Read the `COPY` lines at run time** (chosen): no list to maintain. A Dockerfile change is itself refused, so the
  working-tree Dockerfiles are good enough.
* Hand-written list guarded by a test: simpler code, but a second place to edit for every new `COPY`.
* For settings, comparing only the keys prod reads: fewer refusals, much more code and a key list that can drift.

## Report

Report details are short codes without paths. The detail carries the code, both commits and the path count; the paths
are printed on the console (the handshake error message and `sync.doctor`).
