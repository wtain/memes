"""The sync registry classifies every table of Storage/models.py; a new or misplaced table fails here (project P1)."""
from sqlalchemy import Integer

from Storage.models import Base
from sync import registry
from sync.model import PROD_WRITERS, Klass, Mode, ScopeKind
from sync.render import DOC, render

TABLES = Base.metadata.tables
REG = registry.REGISTRY

# The class boundaries are pinned here on purpose, so moving a table across them is a visible, reviewed change.
PULLED = {
    "meme_saves", "meme_impressions", "search_history", "search_history_tags", "search_not_found", "meme_text_ratings",
    "users", "contributions", "hidden_images",
}
# Class Q: prod-only, never synced (auth epic A1): written by the prod backend, never pulled, shipped or counted as class X.
PROD_ONLY = {"user_identities", "invites", "auth_sessions", "auth_audit"}
EXPECTED_X = {
    "batch_runs", "process_events", "image_metrics", "image_processing_status", "processing_errors", "ocr_text_embeddings",
    "image_classifications", "tmp_duplicates", "tmp_clusters", "duplicate_decisions", "comics_candidates",
    "comics_candidate_images", "image_cuts", "trend_sources", "trends_run_results",
    "comics", "comics_panels", "statistics_snapshots", "ingestion_bulks",
    "look_concepts", "concept_looks", "concept_decisions", "concept_members", "look_suggestions", "look_suggestion_images",
}
EXPECTED_D = set(TABLES) - PULLED - EXPECTED_X - PROD_ONLY
# D tables outside the image scope that are append-only or a single row: upsert is enough, nothing to prune.
NO_PRUNE = {"popularity_absorptions", "contribution_decisions"}
# D tables of an image scope that are not replaced whole per image: the core rows themselves.
NOT_REPLACED_PER_IMAGE = {"images"}


def _fks(table_name):
    """(column name, target table name) for every foreign key of a table."""
    return [(fk.parent.name, fk.column.table.name) for fk in TABLES[table_name].foreign_keys]


def _descends_from_images(name, seen=None):
    """True for `images` and for tables reachable from it through foreign keys (the tables that hang off an image)."""
    seen = seen or set()
    if name == "images":
        return True
    if name in seen:
        return False
    seen.add(name)
    return any(_descends_from_images(target, seen) for _, target in _fks(name) if target != name)


def _image_bounded(name):
    """True when the rows of a shipped table are limited by the promotable image set along its scope chain."""
    scope = REG[name].scope
    if scope.kind in (ScopeKind.IMAGES, ScopeKind.IMAGE_FK):
        return True
    if scope.kind is ScopeKind.VIA:
        return _image_bounded(scope.parent)
    return False


def test_every_table_has_exactly_one_entry_and_no_entry_is_stale():
    missing = sorted(set(TABLES) - set(REG))
    unknown = sorted(set(REG) - set(TABLES))
    assert not missing, f"tables with no sync entry (add them to sync/registry.py): {missing}"
    assert not unknown, f"registry entries for tables that do not exist: {unknown}"


def test_class_mode_and_writer_agree():
    for entry in REG.values():
        assert entry.prod_writer in PROD_WRITERS, entry.name
        if entry.klass is Klass.D:
            assert entry.mode in (Mode.UPSERT_BY_KEY, Mode.REPLACE_PER_IMAGE), entry.name
            assert entry.prod_writer == "sync_writer", entry.name
        elif entry.klass is Klass.P:
            assert entry.mode is Mode.MIRROR_REPLACE, entry.name
            assert entry.prod_writer == "backend_app", entry.name
        elif entry.klass is Klass.Q:
            assert entry.mode is Mode.SKIP and entry.scope.kind is ScopeKind.NEVER, entry.name
            assert entry.prod_writer == "backend_app" and entry.level is None, entry.name
            assert not entry.setval and not entry.prune and not entry.pull_before_promote and not entry.nullify, entry.name
        else:
            assert entry.mode is Mode.SKIP and entry.scope.kind is ScopeKind.NEVER, entry.name
            assert entry.prod_writer == "none" and entry.level is None, entry.name


def test_key_is_the_primary_key():
    for entry in REG.values():
        if entry.klass is Klass.X:
            assert entry.key == (), entry.name
        else:
            assert entry.key == tuple(c.name for c in TABLES[entry.name].primary_key.columns), entry.name


def test_nullify_columns_are_foreign_keys():
    for entry in REG.values():
        fk_columns = {column for column, _ in _fks(entry.name)}
        assert set(entry.nullify) <= fk_columns, f"{entry.name}: nullify names a column that is not a foreign key"
        for column in entry.nullify:
            col = TABLES[entry.name].c[column]
            assert col.nullable and not col.primary_key, f"{entry.name}.{column} is blanked but cannot be NULL"
            assert column != entry.scope.column, f"{entry.name}.{column} is both blanked and the scope column"


def test_class_d_foreign_keys_stay_inside_what_is_shipped():
    """A shipped table may only reference rows that are shipped; otherwise the column is blanked (nullify).

    A target row can be missing on prod when the target is not shipped at all (class X) or when it is limited to the promotable
    images while the referencing table is not (a global set cannot know which image rows were left out).
    """
    for entry in (e for e in REG.values() if e.klass is Klass.D):
        for column, target in _fks(entry.name):
            if target == entry.name:
                assert column in registry.SELF_REFERENCING.get(entry.name, ()), f"{entry.name}.{column} self-reference undeclared"
                continue
            target_entry = REG[target]
            may_be_absent = target_entry.klass is not Klass.D or (not _image_bounded(entry.name) and _image_bounded(target))
            if may_be_absent:
                assert column in entry.nullify, f"{entry.name}.{column} -> {target} may be absent on prod; add it to nullify"


def test_class_p_cascade_from_images_is_declared_as_pull_before_promote():
    """Retiring an image on prod cascades into a P table with ON DELETE CASCADE and would destroy the only copy of that data."""
    for entry in REG.values():
        cascades = any(
            fk.column.table.name == "images" and (fk.ondelete or "").upper() == "CASCADE"
            for fk in TABLES[entry.name].foreign_keys
        )
        if entry.klass is Klass.P:
            assert entry.pull_before_promote is cascades, f"{entry.name}: pull_before_promote must be {cascades}"
        else:
            assert not entry.pull_before_promote, f"{entry.name}: only class P tables can need a pull before a promote"


def test_class_p_foreign_keys_point_only_to_images_or_class_p():
    for entry in (e for e in REG.values() if e.klass is Klass.P):
        for column, target in _fks(entry.name):
            assert target == "images" or REG[target].klass is Klass.P, f"{entry.name}.{column} -> {target}"


def test_level_is_a_topological_order_within_a_class():
    for entry in (e for e in REG.values() if e.klass in (Klass.D, Klass.P)):
        for column, target in _fks(entry.name):
            parent = REG[target]
            if target == entry.name or parent.klass is not entry.klass:
                continue
            assert entry.level > parent.level, f"{entry.name}.{column} loads before its parent {target}"


def test_scope_is_reachable_from_the_promotable_images():
    for entry in (e for e in REG.values() if e.klass in (Klass.D, Klass.P)):
        scope = entry.scope
        fks = dict(_fks(entry.name))
        if scope.kind is ScopeKind.IMAGES:
            assert entry.name == "images"
        elif scope.kind is ScopeKind.IMAGE_FK:
            assert fks.get(scope.column) == "images", f"{entry.name}: {scope.column} is not an FK to images"
        elif scope.kind is ScopeKind.VIA:
            assert fks.get(scope.column) == scope.parent, f"{entry.name}: {scope.column} is not an FK to {scope.parent}"
            assert REG[scope.parent].scope.kind in (ScopeKind.IMAGE_FK, ScopeKind.VIA, ScopeKind.GLOBAL_SET), entry.name
            assert REG[scope.parent].level < entry.level, entry.name
        elif scope.kind is ScopeKind.GLOBAL_SET:
            assert entry.klass is Klass.D, entry.name
        else:
            assert scope.kind is ScopeKind.PROD_ALL and entry.klass is Klass.P, entry.name


def test_a_table_with_a_direct_image_foreign_key_is_scoped_by_it_unless_blanked():
    for entry in (e for e in REG.values() if e.klass is Klass.D and e.name != "images"):
        for column, target in _fks(entry.name):
            if target == "images" and column not in entry.nullify:
                assert entry.scope.kind is ScopeKind.IMAGE_FK and entry.scope.column == column, entry.name


def test_image_scoped_children_are_replaced_whole_and_global_sets_say_whether_they_prune():
    for entry in (e for e in REG.values() if e.klass is Klass.D):
        if _image_bounded(entry.name) and entry.name not in NOT_REPLACED_PER_IMAGE:
            assert entry.mode is Mode.REPLACE_PER_IMAGE, f"{entry.name}: upsert never deletes, so stale rows would linger on prod"
        if not _image_bounded(entry.name):
            assert entry.prune is (entry.name not in NO_PRUNE), f"{entry.name}: prune must be {entry.name not in NO_PRUNE}"
        else:
            assert not entry.prune, entry.name


def test_digest_groups_cover_every_replaced_table_and_every_stale_flag():
    for entry in REG.values():
        if entry.mode is Mode.REPLACE_PER_IMAGE:
            assert entry.digest_group, f"{entry.name}: replaced per image but in no digest group"
        if entry.digest_group:
            assert entry.klass is Klass.D, entry.name
        if entry.klass is Klass.D and "stale" in TABLES[entry.name].columns:
            assert entry.digest_group, f"{entry.name} has a stale flag, so a change of it must show in the digest"
    assert registry.get("image_description_feedback").digest_group  # owner curation of a description (S3 backlog)


def test_class_boundaries_are_pinned():
    assert {e.name for e in REG.values() if e.klass is Klass.X} == EXPECTED_X
    assert {e.name for e in REG.values() if e.klass is Klass.P} == PULLED
    assert {e.name for e in REG.values() if e.klass is Klass.D} == EXPECTED_D
    assert {e.name for e in REG.values() if e.klass is Klass.Q} == PROD_ONLY


def test_prod_write_sets():
    assert set(registry.prod_write_set("backend_app")) == PULLED | PROD_ONLY,         "the prod backend may write exactly the reader-activity (P) and prod-only (Q) tables"
    assert set(registry.prod_write_set("sync_writer")) == set(registry.shipped_tables())
    assert not set(registry.prod_write_set("backend_app")) & set(registry.prod_write_set("sync_writer"))
    assert set(registry.prod_write_set("none")) == set(registry.skipped_tables())
    assert set(registry.pulled_tables()) == PULLED


def test_setval_is_set_exactly_for_integer_primary_keys():
    for entry in (e for e in REG.values() if e.klass in (Klass.D, Klass.P)):
        integer_pk = any(isinstance(c.type, Integer) for c in TABLES[entry.name].primary_key.columns)
        assert entry.setval is integer_pk, f"{entry.name}: setval must be {integer_pk}"


def test_load_and_delete_order_are_complete_and_mirror_each_other():
    for klass in (Klass.D, Klass.P):
        load = registry.load_order(klass)
        flat = [name for level in load for name in level]
        assert sorted(flat) == registry.names(klass) and len(flat) == len(set(flat))
        assert registry.delete_order(klass) == list(reversed(load))


def _excluded():
    return [(e.name, column, reason) for e in REG.values() for column, reason in e.digest_exclude]


def _referenced_columns():
    """(table, column) pairs that some foreign key in the metadata points at."""
    return {(fk.column.table.name, fk.column.name) for table in TABLES.values() for fk in table.foreign_keys}


def test_the_digest_exclusions_are_the_ones_the_design_states():
    got = {(t, c) for t, c, _ in _excluded()}
    assert got == {
        ("ocr_texts", "id"), ("ocr_texts", "created_at"), ("embeddings", "id"), ("embeddings", "created_at"),
        ("tags", "id"), ("tags", "created_at"), ("images", "ingestion_batch_id"),
        ("description_notes", "lemmas_built_at"), ("description_notes", "embedding_built_at"),
        ("ocr_lemmas", "created_at"), ("image_description_embeddings", "created_at"), ("description_lemmas", "created_at"),
        ("meme_profiles", "extracted_at"), ("meme_profiles", "updated_at"),
        ("meme_profile_situation_embeddings", "created_at"), ("description_note_embeddings", "created_at"),
        ("description_note_lemmas", "created_at"),
    }


# The 2026-11-13 audit: every timestamp column of a digest table is either excluded (rebuild bookkeeping) or kept for the reason here.
TIMESTAMP_KEPT = {
    ("images", "created_at"): "registration time, never rewritten by a rebuild",
    ("image_descriptions", "created_at"): "id is referenced, so a regenerated description changes the digest anyway; orders descriptions",
    ("image_description_feedback", "created_at"): "owner curation event",
    ("description_notes", "updated_at"): "owner edit time, staleness evidence of build_tags_from_notes",
}
# Non-timestamp columns that may be excluded (surrogate ids, run bookkeeping); anything else excluded must be a timestamp.
NON_TIMESTAMP_EXCLUDABLE = {("ocr_texts", "id"), ("embeddings", "id"), ("tags", "id"), ("images", "ingestion_batch_id")}


def _timestamp_columns():
    from sqlalchemy import DateTime
    return {(e.name, c.name) for e in REG.values() if e.digest_group for c in TABLES[e.name].columns if isinstance(c.type, DateTime)}


def test_every_timestamp_column_of_a_digest_table_is_audited():
    excluded = {(t, c) for t, c, _ in _excluded()}
    unaudited = _timestamp_columns() - excluded - set(TIMESTAMP_KEPT)
    assert not unaudited, f"timestamp columns neither excluded nor kept with a reason: {sorted(unaudited)}"
    assert not (excluded & set(TIMESTAMP_KEPT)), "a column is both excluded and listed as kept"
    assert set(TIMESTAMP_KEPT) <= _timestamp_columns()
    assert all(reason.strip() for reason in TIMESTAMP_KEPT.values())


def test_an_excluded_column_is_bookkeeping_not_content():
    for table, column, _ in _excluded():
        is_ts = (table, column) in _timestamp_columns()
        assert is_ts or (table, column) in NON_TIMESTAMP_EXCLUDABLE, f"{table}.{column} looks like content, not bookkeeping"


def test_every_excluded_column_exists_on_its_table():
    for table, column, _ in _excluded():
        assert column in TABLES[table].columns, f"{table}.{column} is excluded from the digest but does not exist"


def test_every_digest_exclusion_has_a_reason():
    for table, column, reason in _excluded():
        assert isinstance(reason, str) and reason.strip(), f"{table}.{column}: exclusion without a reason"


def test_digest_exclude_appears_only_on_tables_with_a_digest_group():
    for entry in REG.values():
        if entry.digest_exclude:
            assert entry.digest_group, f"{entry.name}: digest_exclude on a table that is in no digest group"


def test_an_excluded_column_is_never_referenced_by_a_foreign_key():
    referenced = _referenced_columns()
    for table, column, _ in _excluded():
        assert (table, column) not in referenced, f"{table}.{column} is a foreign key target and cannot leave the digest"


def test_stale_flags_feedback_approval_and_popularity_stay_in_the_digest():
    excluded = {(t, c) for t, c, _ in _excluded()}
    assert not {(t, c) for t, c in excluded if c == "stale"}
    assert ("image_description_feedback", "approved") not in excluded
    assert ("images", "popularity") not in excluded
    assert ("meme_profiles", "human_verified") not in excluded
    assert ("description_notes", "updated_at") not in excluded
    assert ("image_descriptions", "created_at") not in excluded
    for table, column in (("image_description_feedback", "approved"), ("images", "popularity")):
        assert column in TABLES[table].columns


def test_every_digest_table_keeps_columns_and_the_primary_keys_others_reference():
    referenced = _referenced_columns()
    for entry in (e for e in REG.values() if e.digest_group):
        excluded = {c for c, _ in entry.digest_exclude}
        kept = set(TABLES[entry.name].columns.keys()) - excluded
        assert kept, f"{entry.name}: the digest would have no columns"
        for column in TABLES[entry.name].primary_key.columns:
            if (entry.name, column.name) in referenced:
                assert column.name in kept, f"{entry.name}.{column.name} is referenced but left out of the digest"


def test_image_extras_is_replaced_per_image_and_images_is_the_only_image_scoped_upsert():
    extras = registry.get("image_extras")
    assert extras.mode is Mode.REPLACE_PER_IMAGE and extras.digest_group == "core" and extras.level == 1
    upserts = {e.name for e in REG.values() if e.klass is Klass.D and _image_bounded(e.name) and e.mode is Mode.UPSERT_BY_KEY}
    assert upserts == {"images"}


def test_the_absorptions_note_says_insert_or_close():
    note = registry.get("popularity_absorptions").notes
    assert "insert-or-close" in note and "append-only upsert" not in note
    assert "absorb row, then its reverse row, then UPDATE" in note


def test_the_rendered_page_lists_the_digest_exclusions():
    page = render()
    assert "## Digest exclusions" in page and "`images.ingestion_batch_id`" in page


def test_the_rendered_page_is_current():
    current = DOC.read_text(encoding="utf-8") if DOC.exists() else ""
    assert current == render(), "docs/sync-registry.md is stale: run `python -m sync.render --write`"


def test_q_tables_are_neither_pulled_nor_shipped():
    q = set(registry.prod_only_tables())
    assert q == PROD_ONLY
    assert not q & set(registry.pulled_tables())
    assert not q & set(registry.shipped_tables())
    assert not q & set(registry.skipped_tables()), "class Q is not class X: prod has rows there (verify D6 must not count them)"
    for klass in (Klass.D, Klass.P):
        assert not q & {t for level in registry.load_order(klass) for t in level}
    assert not any(REG[t].digest_group for t in q)
    assert not q & set(registry.prod_write_set("sync_writer"))


def test_q_foreign_keys_point_only_to_class_p_or_q():
    """A prod-only row may reference only rows that exist on prod independently of a promote (the accounts)."""
    for entry in (e for e in REG.values() if e.klass is Klass.Q):
        for column, target in _fks(entry.name):
            assert REG[target].klass in (Klass.P, Klass.Q), f"{entry.name}.{column} -> {target}"


def test_users_is_pulled_mirror():
    users = registry.get("users")
    assert users.klass is Klass.P and users.mode is Mode.MIRROR_REPLACE and users.scope.kind is ScopeKind.PROD_ALL
    assert users.key == ("id",) and users.level == 0 and users.prod_writer == "backend_app"
    assert not users.setval and not users.pull_before_promote
    assert "users" in registry.pulled_tables()


def test_backup_flag_is_set_on_p_and_q_only_and_sessions_are_left_out():
    for entry in REG.values():
        if entry.klass is Klass.P:
            assert entry.backup, entry.name
        elif entry.klass is Klass.Q:
            assert entry.backup is (entry.name != "auth_sessions"), entry.name
        else:
            assert not entry.backup, entry.name
    assert registry.reader_backup_tables() == ["auth_audit", "invites", "user_identities"]


def test_the_rendered_page_has_a_class_q_section():
    page = render()
    assert "## Class Q: prod-only, never synced (4 tables)" in page
    for table in PROD_ONLY:
        assert f"| `{table}` |" in page


def test_backup_includes_auth_audit():
    """The audit trail is class Q, never pulled or shipped, but backed up and readable by the sync reader that runs backup.sh."""
    entry = REG["auth_audit"]
    assert entry.klass is Klass.Q and entry.backup
    assert "auth_audit" in registry.backup_tables()
    assert "auth_audit" in registry.reader_backup_tables()
    assert "auth_audit" not in registry.pulled_tables()


def test_contribution_decisions_is_a_class_d_upsert_global_set_written_by_sync_writer():
    entry = registry.get("contribution_decisions")
    assert entry.klass is Klass.D and entry.mode is Mode.UPSERT_BY_KEY
    assert entry.scope.kind is ScopeKind.GLOBAL_SET and entry.key == ("contribution_id",)
    assert entry.prod_writer == "sync_writer" and entry.level == 0
    assert entry.prune is False and entry.digest_group is None  # never pruned (decision 27); a global set has no per-image digest group
    assert "contribution_decisions" not in registry.backup_tables()  # a class D table is not part of the prod backup
