# Concept Looks, Stage 1 (create and review): Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** On `general`, the owner turns suggested image groups into named templates and subjects, sets thresholds, and gets matching tags.
**Architecture:** A batch job suggests groups from CLIP vectors. New tables hold concepts, looks, decisions and members. Applying a review rebuilds one concept's members and its `LOOK` tags.
**Tech Stack:** SQLAlchemy async, Alembic, pgvector, numpy, FastAPI, React, pytest, vitest.
**Spec:** `docs/superpowers/specs/2026-12-23-concept-looks-design.md` (branch `worktree-concept-looks-design`; work continues there).

Note: tag filtering already exists (`GET /api/images?facets=key:value`); `LOOK` tags use it as they are.

## Global Constraints

- New behaviour only where `concepts.looks.enabled: true` (set in `settings.general.yaml`); otherwise the routes answer 404.
- Kinds: `template`, `subject`. Member levels: `approved`, `sure`, `possible`. Tag source: `LOOK`.
- Defaults (tracked settings): cluster distance 0.12, near-duplicate 0.03, minimum 5 different images.
- Only `active` images. A batch job never writes decisions, centres or thresholds.
- Repositories never commit. Every new route is `DEV_ONLY` in Stage 1.
- TDD; a commit per task; no push. Run each pytest root separately; run all of `tests/integration/` before finishing.
- Commit messages end with the session's two attribution lines.

## Review Focus

- A name containing `,` or `:` would break `facets`: reject with 422. A duplicate name in the same kind, ignoring case: 409. (Task 6)
- A decision for an image that is no longer active, or was deleted: never a member; a deleted id is skipped, the rest applied. (Tasks 4, 6)
- Re-running suggestions must not bring back a dismissed group; an empty library must not crash. (Task 3)
- Rename or delete leaves no old `LOOK` tag, and never touches another concept with the same name in the other kind. (Task 5)
- A look with no approved image left keeps its centre. (Task 5)

### Task 1: Tables and bookkeeping

**Files:** `Storage/models.py`, new migration (down revision `f5c8a2d9e316`), `sync/registry.py`, `repository/cut_copier.py`, `docs/image-derived-data.md`, `docs/schema.md`, `docs/sync-registry.md` (generated).
**Produces:** `LookConcept(id, kind, name)`, `ConceptLook(id, concept_id, centre, sure_max, possible_max)`, `ConceptDecision(concept_id, image_id, verdict, look_id, decided_at)`, `ConceptMember(concept_id, image_id, level, distance, look_id)`, `LookSuggestion(id, centre, size, share, state, suggested_name)`, `LookSuggestionImage(suggestion_id, image_id, distance)`.

- [ ] Constraints: unique `(kind, lower(name))`; unique `(concept_id, image_id)` for decisions and members; `sure_max <= possible_max`; image and concept foreign keys cascade; `look_id` on members is a plain integer; on decisions it is set null.
- [ ] Sync: concepts D (upsert, prune, level 0); members D (replace per image, level 1); the other four X.
- [ ] Recut: decisions are copied to the cut; members and `LOOK` tags are not. Add a failing case to the cut copier tests first.
- [ ] Check: `pytest tests/sync/`, `pytest tests/docs/`, then `python -m sync.render --write`.

### Task 2: Clustering functions

**Files:** `batch/utils/look_clustering.py`, `batch/tests/test_look_clustering.py`.
**Produces:** `knn(x, k) -> (idx, sim)`; `leader_clusters(x, order, max_distance) -> labels`; `build_suggestions(x, *, max_distance, dup_distance, min_distinct) -> list[Suggestion(rows, centre, distinct, share)]`.

- [ ] Test on hand-made vectors: two tight groups and a chain give separate groups, not one chain; five copies of one image count as 1 distinct and are dropped.
- [ ] Order: densest first (mean distance to 10 nearest). Join the closest centre if under `max_distance`, else start a group; the centre is the normalised running sum.
- [ ] `share` = mean fraction of each member's min(10, n-1) neighbours inside the group. Sort by `share * log(distinct)`, descending.

### Task 3: Suggestion job

**Files:** `batch/suggest_concept_looks.py`, `repository/look_concepts.py`, `environments/batch_registry.yaml`, settings, `docs/batches/{reference,inventory}.md`, `CLAUDE.md` pipeline list.
**Produces:** run kind `suggest_concept_looks`; `LookConceptsRepository.replace_pending_suggestions(items)`.

- [ ] Integration tests: a second run keeps dismissed rows and skips groups within 0.05 of a dismissed centre; groups within a look's `possible_max` are skipped; zero embeddings succeeds with zero rows.
- [ ] Pre-fill `suggested_name` from an old reference picture (`concept_images`) within 0.07 of the centre.
- [ ] Report progress with `ProgressTracker(total, label="suggest_concept_looks", unit="images")`.

### Task 4: Membership and thresholds (pure)

**Files:** `repository/look_membership.py`, `tests/rules/test_look_membership.py`.
**Produces:** `member_level(distances: dict[int, float], looks: list[Look], verdict: str | None) -> Member | None`; `propose_thresholds(approved: list[float], rejected: list[float], margin=0.003) -> tuple[float | None, float | None]`.

- [ ] Tests: rejected beats a close look; approved beats distance; no `sure_max` gives at most `possible`; the best level wins across looks.
- [ ] Thresholds: `possible = max(approved) + margin`; `sure = min(min(rejected) - margin, possible)`. With no rejects, `sure = max(approved) + margin` and `possible = max(sure, 0.12)`. With no approvals, `(None, None)`.

### Task 5: Recalculate a concept

**Files:** `repository/look_concepts.py`, `tests/integration/test_look_concepts_repository.py`.
**Produces:** `recalculate(concept_id: int) -> dict[str, int]` (counts per level); `rename(concept_id, name)`; `delete(concept_id)`.

- [ ] Tests: centre = normalised mean of the look's approved images; members and `LOOK` tags match the rules; tags of other sources and concepts are untouched.
- [ ] Distances with an exact filter `embedding <=> centre <= possible_max`, never an ordered index scan. One transaction.

### Task 6: Service and API

**Files:** `Backend/app/services/look_concept_service.py`, `Backend/app/api/look_concepts.py`, `main.py` (dev-only routers), `stage_policy.py`, `shared/schemas/lookconcept*.schema.json` and generated types, `backend_api.md`, `Backend/tests/test_look_concepts_endpoints.py`.
**Produces** (under `/api/look-concepts`): `GET /suggestions`, `POST /suggestions/{id}/dismiss`, `GET /`, `GET /{id}`, `POST /` (kind, name, suggestionId, approvedIds, rejectedIds), `POST /{id}/looks`, `GET /{id}/looks/{lookId}/candidates`, `POST /{id}/looks/{lookId}/apply` (approvedIds, rejectedIds, sureMax, possibleMax), `PATCH /{id}`, `DELETE /{id}`, `DELETE /{id}/looks/{lookId}`.

- [ ] Endpoint tests first, including the 422, 409, 404-when-disabled and deleted-id cases.
- [ ] Candidates come nearest first, paged, with distance, decision, both current and proposed thresholds. A new look allows candidates up to 0.12.

### Task 7: Web screens

**Files:** `pages/LookConceptsPage.tsx`, `pages/LookReviewPage.tsx` and tests, `api/MemesApi.ts`, `HttpMemesApi.ts`, `app/router.tsx` (`/admin/concepts`, `/admin/concepts/:id`), navigation.

- [ ] Suggestions list: New concept, Add to existing, Dismiss. Shown images are ticked; unticked ones are sent as rejected, unseen ones not at all.
- [ ] Review: images in distance order with both threshold lines, approve or reject, move a line, Apply, reload.
- [ ] Check: `tsc -b`, `eslint src/`, `vitest run`.

### Task 8: Acceptance on general (your steps)

- [ ] You: `alembic upgrade head` on each environment, delete `CONCEPT` tags on `general`, run the suggestion job, restart the backend.
- [ ] Make one template and one two-look subject; confirm the tags filter on the search page. Note how good the proposed thresholds are.
- [ ] Do not promote to prod until prod has the migration.

## Later plans

- Stage 2: marked "Possibly" section with approve and reject, `/concepts` lists the new concepts.
- Stage 3: match new images after ingestion, prod sync rollout, stop the old concept jobs on `general`.
