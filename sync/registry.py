"""The dev/prod sync registry: one entry per table of Storage/models.py (epic environment-data-sync, project P1).

Says which stage owns each table, whether and how it is synced, in which order, and who may write it on prod. The promote
tool (P2), the pull tool (P4), the prod roles script (P5) and the drift report (P6) read this instead of keeping table lists of
their own. tests/sync/ fails when a table is missing, misclassified or out of order.

Design: docs/superpowers/specs/2026-11-12-environment-data-sync/2026-11-12-p1-sync-registry-design.md
Classes and rationale: .../2026-11-12-s1-data-classification.md and the decisions log in .../README.md

Add a table in a migration -> add its entry here (the test tells you), then `python -m sync.render --write`.
Standard library only.
"""
from sync.model import (
    GLOBAL_SET,
    IMAGES,
    NEVER,
    PROD_ALL,
    Klass,
    Mode,
    TableSync,
    image_fk,
    via,
)

D, P, X, Q = Klass.D, Klass.P, Klass.X, Klass.Q
UPSERT, REPLACE, MIRROR, SKIP = Mode.UPSERT_BY_KEY, Mode.REPLACE_PER_IMAGE, Mode.MIRROR_REPLACE, Mode.SKIP


def _d(name, mode, scope, key, level, digest=None, nullify=(), setval=False, prune=False, notes="", digest_exclude=()):
    return TableSync(
        name, D, mode, scope, tuple(key), level, digest, "sync_writer", tuple(nullify), setval, prune, False, notes,
        tuple(digest_exclude),
    )


def _p(name, key, level, setval=False, pull_first=False, notes=""):
    return TableSync(
        name, P, MIRROR, PROD_ALL, tuple(key), level, None, "backend_app", (), setval, False, pull_first, notes, backup=True
    )


def _q(name, key, notes, backup=True):
    """Prod-only, never pulled or promoted: the prod backend writes it, no sync tool loads it. A backed-up Q table (the default)
    still leaves the VPS inside the backup dump that `sync.fetch_backup` copies to dev, so that dump carries personal data.
    `backup=False` for rows worthless after a restore (sessions)."""
    return TableSync(name, Q, SKIP, NEVER, tuple(key), None, None, "backend_app", (), False, False, False, notes, backup=backup)


def _x(name, notes):
    return TableSync(name, X, SKIP, NEVER, (), None, None, "none", (), False, False, False, notes)


_REBUILD_TS = "rebuild timestamp: a rebuild with the same content is not a change"

_ENTRIES = (
    # ---- class D: dev-origin, shipped ------------------------------------------------------------------------------
    _d("images", UPSERT, IMAGES, ("id",), 0, "core", nullify=("ingestion_batch_id",),
       notes="active and unflagged only; popularity promoted as a value; ingestion_batch_id blanked",
       digest_exclude=(("ingestion_batch_id", "blanked on prod, so it never matches dev: run bookkeeping"),)),
    _d("image_extras", REPLACE, image_fk(), ("image_id",), 1, "core",
       notes="remarks only, replaced whole with the image's other rows so a removed remark leaves prod; flagged images are not "
             "shipped, so flagged is always false on prod"),
    _d("ocr_texts", REPLACE, image_fk(), ("id",), 1, "ocr", notes="includes the stale flag",
       digest_exclude=(("id", "unreferenced surrogate id: a rebuild with the same content is not a change"), ("created_at", _REBUILD_TS))),
    _d("ocr_lemmas", REPLACE, image_fk(), ("image_id", "lemma"), 1, "ocr", notes="includes the stale flag",
       digest_exclude=(("created_at", _REBUILD_TS),)),
    _d("embeddings", REPLACE, image_fk(), ("id",), 1, "clip", notes="CLIP 512-d",
       digest_exclude=(("id", "unreferenced surrogate id: a rebuild with the same content is not a change"), ("created_at", _REBUILD_TS))),
    _d("tags", REPLACE, image_fk(), ("id",), 1, "tags", notes="all sources; includes the stale flag",
       digest_exclude=(("id", "unreferenced surrogate id: a rebuild with the same content is not a change"), ("created_at", _REBUILD_TS))),
    _d("image_descriptions", REPLACE, image_fk(), ("id",), 1, "desc", notes="parent of the description tables"),
    _d("image_description_embeddings", REPLACE, via("image_descriptions", "image_description_id"),
       ("image_description_id",), 2, "desc", notes="1024-d",
       digest_exclude=(("created_at", _REBUILD_TS),)),
    _d("description_lemmas", REPLACE, via("image_descriptions", "image_description_id"),
       ("image_description_id", "lemma"), 2, "desc", digest_exclude=(("created_at", _REBUILD_TS),)),
    _d("image_description_feedback", REPLACE, via("image_descriptions", "image_description_id"),
       ("image_description_id",), 2, "desc", notes="owner curation; must stay in the digest"),
    _d("meme_profiles", REPLACE, image_fk(), ("image_id",), 1, "profile", notes="includes human-verified profiles",
       digest_exclude=(("extracted_at", "rebuild timestamp: written with updated_at on every extraction; not read by the retrieval"),
                       ("updated_at", "set together with extracted_at on every write; a human save or confirm also changes "
                                      "human_verified, values or taxonomy_version, which stay in the digest"))),
    _d("meme_profile_values", REPLACE, via("meme_profiles", "image_id"), ("image_id", "axis", "value_key"), 2, "profile"),
    _d("meme_profile_situation_embeddings", REPLACE, via("meme_profiles", "image_id"), ("image_id",), 2, "profile",
       notes="1024-d, bound to a model name and digest",
       digest_exclude=(("created_at", _REBUILD_TS),)),
    _d("description_notes", REPLACE, image_fk(), ("image_id",), 1, "note", notes="owner curation",
       digest_exclude=(("lemmas_built_at", "pure bookkeeping of the lemma job"),
                       ("embedding_built_at", "pure bookkeeping of the embedding job"))),
    _d("description_note_lemmas", REPLACE, image_fk(), ("image_id", "lemma"), 1, "note",
       digest_exclude=(("created_at", _REBUILD_TS),)),
    _d("description_note_embeddings", REPLACE, via("description_notes", "description_note_id"),
       ("description_note_id",), 2, "note", notes="1024-d", digest_exclude=(("created_at", _REBUILD_TS),)),
    _d("concepts", UPSERT, GLOBAL_SET, ("id",), 0, setval=True, prune=True, notes="integer ids: one origin, replaced as a set"),
    _d("concept_image_sets", UPSERT, GLOBAL_SET, ("id",), 1, setval=True, prune=True),
    _d("concept_images", UPSERT, GLOBAL_SET, ("id",), 2, setval=True, prune=True),
    _d("concept_text_sets", UPSERT, GLOBAL_SET, ("id",), 1, setval=True, prune=True, notes="empty today; kept for parity"),
    _d("concept_texts", UPSERT, GLOBAL_SET, ("id",), 2, setval=True, prune=True, notes="empty today; kept for parity"),
    _d("popularity_absorptions", UPSERT, GLOBAL_SET, ("id",), 0, nullify=("batch_run_id",),
       notes="insert-or-close, no FK to images (an existing absorb row may later gain reversed_by_id when a reverse row closes it); "
             "load in created_at order (absorb row, then its reverse row, then UPDATE the absorb "
             "row's reversed_by_id): the shape check and the open-loser unique index forbid a NULL-first load"),
    _d("contribution_decisions", UPSERT, GLOBAL_SET, ("contribution_id",), 0, prune=False,
       notes="owner decisions on pulled contributions; never pruned (decision 27); no FK to contributions (other origin)"),
    # ---- class P: prod-origin reader activity, pulled ---------------------------------------------------------------
    _p("meme_saves", ("id",), 0),
    _p("meme_impressions", ("id",), 0, setval=True, notes="bigint id: the dev sequence moves past max(id) after a pull"),
    _p("search_history", ("id",), 0),
    _p("search_history_tags", ("id",), 1, notes="FK to search_history"),
    _p("search_not_found", ("id",), 0),
    _p("meme_text_ratings", ("id",), 0, pull_first=True,
       notes="FK to images with CASCADE: pull before any promote retires an image; skip ratings of images missing on dev"),
    _p("users", ("id",), 0, notes="prod-origin accounts; pulled so dev can show who contributed"),
    _p("contributions", ("id",), 0, notes="prod-origin; pulled for owner review"),
    _p("hidden_images", ("id",), 0, notes="prod-origin takedown state; pulled so dev can list it"),
    # ---- class Q: prod-only, never pulled or promoted (auth epic A1); backed-up ones reach dev in the fetched dump ----
    _q("user_identities", ("provider", "subject"), "Google account links of prod users"),
    _q("invites", ("id",), "registration invites"),
    _q("auth_sessions", ("id",), "login sessions (token hashes); worthless after a restore", backup=False),
    _q("auth_audit", ("id",), "who changed accounts, no emails"),
    # ---- class X: dev-only, never synced ----------------------------------------------------------------------------
    _x("batch_runs", "run tracking"),
    _x("ingestion_bulks", "ingestion bulk lifecycle (dev only)"),
    _x("process_events", "business metrics of dev review flows"),
    _x("image_metrics", "OCR timing scratch"),
    _x("image_processing_status", "pipeline skip markers; prod runs no pipelines"),
    _x("processing_errors", "no writers"),
    _x("ocr_text_embeddings", "duplicate matching only"),
    _x("image_classifications", "text-heavy classifier, review UI only"),
    _x("tmp_duplicates", "rebuildable candidate pairs"),
    _x("tmp_clusters", "rebuildable clusters"),
    _x("duplicate_decisions", "consumed by clusterize only; back up on dev"),
    _x("comics", "not shipped (decision 22): a built comics reaches prod as an ordinary image; comics routes are dev-only"),
    _x("comics_panels", "not shipped (decision 22)"),
    _x("statistics_snapshots", "statistics page dropped on prod (decision 25)"),
    _x("comics_candidates", "review suggestions"),
    _x("comics_candidate_images", "review suggestions"),
    _x("image_cuts", "recut proposals, admin only"),
    # concept looks, stage 1: dev only; look_concepts and concept_members become class D in stage 3 (their sure matches
    # already reach prod as LOOK rows of tags)
    _x("look_concepts", "named concepts; class D from stage 3"),
    _x("concept_looks", "centres and thresholds of the looks"),
    _x("concept_decisions", "owner approve/reject; back up on dev"),
    _x("concept_members", "rebuilt from looks and decisions; class D from stage 3"),
    _x("look_suggestions", "review suggestions"),
    _x("look_suggestion_images", "review suggestions"),
    _x("trend_sources", "trends_batch stays on dev; hidden on prod"),
    _x("trends_run_results", "trends_batch stays on dev; hidden on prod"),
)

REGISTRY: dict[str, TableSync] = {entry.name: entry for entry in _ENTRIES}
if len(REGISTRY) != len(_ENTRIES):
    raise RuntimeError("duplicate registry entry")

# The one declared exception to "a table loads after the tables it references": a self-referencing foreign key.
SELF_REFERENCING = {"popularity_absorptions": ("reverses_id", "reversed_by_id")}


def get(name: str) -> TableSync:
    return REGISTRY[name]


def names(klass: Klass | None = None) -> list[str]:
    return sorted(e.name for e in REGISTRY.values() if klass is None or e.klass == klass)


def shipped_tables() -> list[str]:
    return names(D)


def pulled_tables() -> list[str]:
    return names(P)


def skipped_tables() -> list[str]:
    return names(X)


def prod_only_tables() -> list[str]:
    return names(Q)


def reader_backup_tables() -> list[str]:
    """The class Q tables in the prod backup: the sync reader (the role backup.sh dumps as) gets SELECT on exactly these, nothing else
    of class Q (ruling R4 of the auth epic A1)."""
    return [t for t in names(Q) if REGISTRY[t].backup]


def backup_tables() -> list[str]:
    """The tables of the prod backup: class P first, then class Q, each sorted. The order is for readability only: pg_dump and
    pg_restore order table data by foreign-key dependency themselves."""
    return [t for klass in (P, Q) for t in names(klass) if REGISTRY[t].backup]


def load_order(klass: Klass) -> list[list[str]]:
    """Tables of a class grouped by level, parents first; tables within a level are independent of each other."""
    levels: dict[int, list[str]] = {}
    for entry in REGISTRY.values():
        if entry.klass == klass:
            levels.setdefault(entry.level, []).append(entry.name)
    return [sorted(levels[level]) for level in sorted(levels)]


def delete_order(klass: Klass) -> list[list[str]]:
    """Reverse of load_order: children before parents."""
    return list(reversed(load_order(klass)))


def digest_groups() -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for entry in REGISTRY.values():
        if entry.digest_group:
            groups.setdefault(entry.digest_group, []).append(entry.name)
    return {group: sorted(tables) for group, tables in sorted(groups.items())}


def prod_write_set(role: str) -> list[str]:
    """Tables a role may write on prod (input of the P5 grants and of the S5 role test)."""
    return sorted(e.name for e in REGISTRY.values() if e.prod_writer == role)


def prod_delete_set(role: str) -> list[str]:
    """The subset of `prod_write_set(role)` the role may also DELETE from: only tables the promote replaces per image."""
    return sorted(e.name for e in REGISTRY.values() if e.prod_writer == role and e.delete_ok)


def setval_tables() -> list[str]:
    return sorted(e.name for e in REGISTRY.values() if e.setval)
