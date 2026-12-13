"""Auth A6 Task 3: the contribution-inbox file step of `sync.pull` (plan docs/superpowers/plans/2026-12-06-a6-uploads-on-prod.md, D12 to D16;
interfaces.md a, g).

SECURITY: an upload is UNTRUSTED bytes (a contributor sent it from the internet). This module never opens, decodes, previews or executes the
content: it moves bytes and hashes them, nothing else (the format checks are the ingestion's job on dev, which treats the inbox as hostile
input). Consumers of the pulled files must sanitise them like any other inbox file.

Flow (stage 3 of `pull_state.json`, after the bug-report step), all through the gate's `inbox` target (gate version 2 and newer; an older gate
skips the step with the check `contribution_inbox_gate_old`, nothing is sent):
1. `pull-list inbox`: flat regular files named `<contribution id>.<ext>` and settled for 60 s, with size and sha256. The client checks every name
   against the same rule and applies its own caps (`sync.pull.contribution_inbox.*`); anything else is counted, never fetched, never deleted.
2. Ledger `contribution_inbox_ledger.json` in the pull state directory, `{name: sha256}` of files received and not yet deleted on prod (D13).
   A listed file whose sha256 is in the ledger under any name is never fetched again (the dev copy may already have been moved out of the
   inbox by `ingest_hash_dedup`): it is added to the ledger under its own name and only deleted on prod.
3. `pull-tar inbox` of the rest into a temp tar in the state directory, read member by member (never unpacked as a whole): each body is streamed
   into `<dev_dir>/.contribpull/` (a directory, which ingestion skips), its sha256 compared with the listed one, fsynced, published without
   clobbering as `contrib-<first 8 hex of the id>-<first 12 hex of the sha256>.<ext>`, and only then recorded in the ledger (atomic write).
4. `delete-verified inbox` of every ledger entry: the ledger entry alone authorises it (dev's ingestion moves files out of the inbox, so a
   dev-file check would refetch and duplicate them). Prod deletes a file only when its hash still equals. An entry is dropped when the gate
   answers `deleted` or `missing`; one it keeps (`mismatch`: changed after the listing) stays, and the changed file is pulled again as a new
   sha256. With no answer (exit 1 and an empty stdout, a failed ssh) nothing is assumed; the next pull sends the pairs again.

The dry run (`plan_report`) only lists: it writes nothing on dev, prod or in the state directory, and what it reports is the contribution id of
each file (the uuid part of its name), counts and byte totals, never file names, hashes or bodies. Errors are fixed codes; no file name or
sha256 is ever logged.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sync.config import PreconditionError, atomic_write
from sync.pull import bugreports, state
from sync.pull.bugreports import MIB, SHA_RE, Caps, Listed, _is_within

# The gate's INBOX_NAME_RE (deploy/prod/memesync-gate.py), used with fullmatch: a lowercase canonical uuid and one of the eight upload extensions.
NAME_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(?:jpg|jpeg|png|gif|webp|bmp|tif|tiff)")
DEFAULT_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff")
SETTING = "pull.contribution_inbox."
TARGET = "inbox"
TMP_DIR_NAME = ".contribpull"  # temp files of the step, inside dev_dir: a directory, so ingest_hash_dedup never takes one (D14)
MIN_GATE_VERSION = 2
CHECK_ID = "contribution_inbox_listing"
GATE_OLD_CHECK = "contribution_inbox_gate_old"
LEDGER_CHECK = "contribution_inbox_ledger_unreadable"
LISTING_FAILED_CHECK = "contribution_inbox_listing_failed"
TMP_RE = re.compile(r"\.bugpull-[0-9a-f]{12}\.tmp")  # the member temp files of bugreports._store_member (fullmatch); nothing else is swept
MAX_DETAIL = 80


class LedgerUnreadable(PreconditionError):
    """The ledger exists but is not a valid `{name: sha256}` document: the step stops and never overwrites it (fixed code, no content)."""

    code = LEDGER_CHECK


class ListingFailed(PreconditionError):
    """`pull-list inbox` failed (e.g. a v2 gate whose inbox directory is missing). The dry run reports it as an attention check with a
    fixed code (no name, path or gate text); the apply's step fails closed (partial, nothing fetched or deleted)."""

    code = LISTING_FAILED_CHECK


@dataclass
class InboxPlan:
    fetch: list = field(default_factory=list)  # Listed to fetch (within the caps)
    adopt: list = field(default_factory=list)  # Listed whose sha256 the ledger already holds under another name: delete only, never fetched
    same_sha: list = field(default_factory=list)  # Listed with the same sha256 as a file of `fetch`: adopted once that one is received
    ledger_names: list = field(default_factory=list)  # names of the ledger entries: each is sent to delete-verified
    anomalies: int = 0
    not_allowed: int = 0
    too_big: int = 0
    deferred: int = 0

    @property
    def to_delete(self) -> list:
        return sorted(set(self.ledger_names) | {f.name for f in self.fetch + self.adopt + self.same_sha})


def contribution_id(name: str) -> str:
    """The uuid part of an inbox name (`<id>.<ext>`)."""
    return name.split(".", 1)[0]


def dev_name(listed: Listed) -> str:
    """`contrib-<first 8 hex of the id>-<first 12 hex of the sha256>.<ext>` (D15): never derived from anything the contributor typed."""
    return f"contrib-{listed.name[:8]}-{listed.sha[:12]}.{listed.name.rsplit('.', 1)[1]}"


def caps_from(settings: Any) -> Caps:
    def get(key, default):
        value = settings.get(SETTING + key) if settings is not None else None
        return default if value is None else value

    exts = tuple(str(e).lower() for e in (get("allowed_extensions", DEFAULT_EXTENSIONS) or ()))
    return Caps(exts, int(float(get("max_file_mb", 20)) * MIB), int(get("max_files", 2000)), int(float(get("max_total_mb", 2048)) * MIB))


# ---------------------------------------------------------------------------------------------------------------------------------
# where the files land (D15)

def _absolute(raw: Any, root: Path) -> Path:
    path = Path(str(raw))
    return path if path.is_absolute() else Path(root) / path


def _overlaps(a: Path, b: Path) -> bool:
    return _is_within(a, b) or _is_within(b, a)


def dev_dir(settings: Any) -> Path:
    """The dev directory the uploads are published into.

    Without a profile: tracked `sync.pull.contribution_inbox.dev_dir` when set (resolved against the repo root), else the shell's
    `PATH_INGESTION_SOURCE` (dev's ingestion inbox), else a precondition error (never a guess). The image library itself (`BASE_PATH`) or a
    directory containing it is refused; `BASE_PATH/inbox` is allowed (the backend's rule for the ingestion inbox).

    With a profile (`--profile staging`) only the tracked key counts, resolved against the repo root; the shell is never asked for a target.
    The real guard against the live inbox is `sync.config.check_profile_targets`, which runs before anything is opened and reads the env files
    themselves: the key must not overlap the `BASE_PATH` or `PATH_INGESTION_SOURCE` of `environments/.env.<env>.<profile>` or of any live
    `.env.<env>`. (By the time this runs, `connect.load_dev_urls` has removed the shell's `PATH_INGESTION_SOURCE` and `BASE_PATH` and loaded
    the profile's dev file, so the process environment holds the staging values at most; the overlap check below is a second line only.)"""
    raw = settings.get(SETTING + "dev_dir") if settings is not None else None
    root = getattr(settings, "root", None) or Path.cwd()
    base = os.environ.get("BASE_PATH")
    profile = getattr(settings, "profile", None)
    if profile:
        if not raw:
            raise PreconditionError(f"profile {profile}: sync.pull.contribution_inbox.dev_dir is not set (never the shell's PATH_INGESTION_SOURCE)")
        path = _absolute(raw, root)
        live = os.environ.get("PATH_INGESTION_SOURCE")
        if live and _overlaps(path, Path(live)):
            raise PreconditionError(f"profile {profile}: sync.pull.contribution_inbox.dev_dir is the live PATH_INGESTION_SOURCE or overlaps it")
        if base and _overlaps(path, Path(base)):
            raise PreconditionError(f"profile {profile}: sync.pull.contribution_inbox.dev_dir overlaps the dev BASE_PATH")
        return path
    if raw:
        path = _absolute(raw, root)
    else:
        live = os.environ.get("PATH_INGESTION_SOURCE")
        if not live:
            raise PreconditionError("the dev ingestion inbox is unknown: set PATH_INGESTION_SOURCE or sync.pull.contribution_inbox.dev_dir")
        path = Path(live)
    if base and _is_within(Path(base), path):
        raise PreconditionError("the contribution inbox target must not be the dev BASE_PATH or contain it")
    return path


# ---------------------------------------------------------------------------------------------------------------------------------
# ledger {name: sha256}

def load_ledger(directory: Path) -> dict:
    """The open entries: files received on dev whose prod delete is not confirmed yet. A missing file is an empty ledger (a first run; a
    ledger lost outright cannot be told from one). Anything else that is not a valid `{name: sha256}` object (unreadable, not JSON, not an
    object, a single invalid entry) raises LedgerUnreadable: guessing would refetch those files and publish second copies, and the next write
    would destroy the evidence. The caller stops the step and never writes the file."""
    path = Path(directory) / state.CONTRIBUTION_LEDGER_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise LedgerUnreadable(LEDGER_CHECK) from None
    try:
        doc = json.loads(text)
    except ValueError:
        raise LedgerUnreadable(LEDGER_CHECK) from None
    valid = isinstance(doc, dict) and all(isinstance(k, str) and NAME_RE.fullmatch(k) and isinstance(v, str) and SHA_RE.fullmatch(v)
                                          for k, v in doc.items())
    if not valid:
        raise LedgerUnreadable(LEDGER_CHECK)
    return dict(doc)


def write_ledger(directory: Path, ledger: dict) -> None:
    atomic_write(Path(directory) / state.CONTRIBUTION_LEDGER_FILE, json.dumps(dict(sorted(ledger.items())), indent=2) + "\n")


# ---------------------------------------------------------------------------------------------------------------------------------
# planning

def parse_listing(raw: bytes) -> tuple:
    """`(files, anomalies)` of a `pull-list inbox` answer (the bug-report parser with the inbox name rule)."""
    return bugreports.parse_listing(raw, NAME_RE)


def select(files: list, anomalies: int, ledger: dict, caps: Caps) -> InboxPlan:
    plan = InboxPlan(anomalies=anomalies, ledger_names=sorted(ledger))
    received = set(ledger.values())
    fetching: set = set()
    total = 0
    for f in files:
        ext = "." + f.name.rsplit(".", 1)[1]
        if ext not in caps.extensions:
            plan.not_allowed += 1
        elif f.size > caps.max_file:
            plan.too_big += 1
        elif ledger.get(f.name) == f.sha:
            continue  # received earlier, its prod delete is still open: it is in ledger_names
        elif f.sha in received:
            plan.adopt.append(f)
        elif f.sha in fetching:
            plan.same_sha.append(f)
        elif len(plan.fetch) >= caps.max_files or total + f.size > caps.max_total:
            plan.deferred += 1
        else:
            plan.fetch.append(f)
            fetching.add(f.sha)
            total += f.size
    return plan


def gate_supports_inbox(transport: Any) -> bool:
    """The gate's handshake version is 2 or newer (the `inbox` argument of the pull verbs, D12). Raises GateFailure when unreachable."""
    reply = transport.handshake()
    try:
        return int(str(reply.get("version"))) >= MIN_GATE_VERSION
    except (TypeError, ValueError, AttributeError):
        return False


def make_plan(settings: Any, transport: Any, directory: Path) -> InboxPlan:
    reply = transport.pull_list(target=TARGET)
    if not reply.ok:
        raise ListingFailed(f"contribution inbox listing failed: {reply.reason or reply.code}")
    files, anomalies = parse_listing(reply.out)
    return select(files, anomalies, load_ledger(directory), caps_from(settings))


def _listing_detail(plan: InboxPlan) -> str:
    counts = {"anomalies": plan.anomalies, "not_allowed": plan.not_allowed, "too_big": plan.too_big, "deferred": plan.deferred}
    parts = [f"to_fetch={len(plan.fetch)}", f"fetch_bytes={sum(f.size for f in plan.fetch)}"] + [f"{k}={v}" for k, v in counts.items() if v]
    while len(",".join(parts)) > MAX_DETAIL and len(parts) > 1:
        parts.pop(1)  # the byte total goes first, then the to_fetch count; the anomaly counts are what the owner must see
    return ",".join(parts)


def plan_report(settings: Any, transport: Any = None, gate_ok: bool | None = None) -> tuple:
    """`(lists, checks)` for the report section of a dry run (contribution ids, counts and codes only). Nothing is written anywhere."""
    if transport is None:
        return {}, []
    if gate_ok is None:
        gate_ok = gate_supports_inbox(transport)
    if not gate_ok:
        return {}, [{"id": GATE_OLD_CHECK, "status": "attention", "severity": "info", "detail": f"gate_version_below_{MIN_GATE_VERSION}"}]
    try:
        plan = make_plan(settings, transport, Path(settings.state_dir))
    except LedgerUnreadable:
        return {}, [{"id": LEDGER_CHECK, "status": "attention", "severity": "info", "detail": "step_stopped_restore_or_remove_the_ledger"}]
    except ListingFailed:  # the rest of the pull dry run goes on; the apply's inbox step would end partial
        return {}, [{"id": LISTING_FAILED_CHECK, "status": "attention", "severity": "info", "detail": "gate_pull_list_inbox_failed"}]
    if plan.fetch:
        dev_dir(settings)  # fail before any write (exit 2) when the destination cannot be named or is refused
    lists = {"contribution_inbox_to_fetch": sorted({contribution_id(f.name) for f in plan.fetch}),
             "contribution_inbox_to_delete_on_prod_after_verified_pull": sorted({contribution_id(n) for n in plan.to_delete})}
    attention = plan.anomalies or plan.not_allowed or plan.too_big or plan.deferred
    return lists, [{"id": CHECK_ID, "status": "attention" if attention else "ok", "severity": "info", "detail": _listing_detail(plan)}]


# ---------------------------------------------------------------------------------------------------------------------------------
# apply

def _result(status: str, pulled: int = 0, deleted: int = 0, failed: int = 0) -> dict:
    return {"status": status, "pulled": pulled, "deleted_on_prod": deleted, "failed": failed}


def _sweep(tmp_dir: Path, started: float) -> None:
    """Remove the step's own stale member temp files (a hard kill between the temp write and the publish leaves one): only regular files whose
    name is the temp pattern and that are older than this run's start. A link is never followed (lstat), nothing else is touched."""
    try:
        names = os.listdir(tmp_dir)
    except OSError:
        return
    for name in names:
        if not TMP_RE.fullmatch(name):
            continue
        path = tmp_dir / name
        with contextlib.suppress(OSError):
            st = os.lstat(path)
            if stat.S_ISREG(st.st_mode) and st.st_mtime < started:
                os.unlink(path)


def _real_dir(path: Path) -> bool:
    """`path` is a directory and not a link or junction (lstat), so temp files are never written through one."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not getattr(st, "st_reparse_tag", 0)


def run(settings: Any, transport: Any, state_dir: Any, run_id: str, gate_ok: bool | None = None) -> dict:
    """The inbox step of an apply: `{status: done|partial|skipped, pulled, deleted_on_prod, failed}` (state `contribution_inbox`).
    An unreadable ledger stops the step: partial, nothing fetched, nothing deleted, the file left exactly as it is."""
    if transport is None:
        return state.skipped_bug_reports()
    started = time.time()
    directory = Path(state_dir)
    try:
        if gate_ok is None:
            gate_ok = gate_supports_inbox(transport)
        if not gate_ok:
            return state.skipped_bug_reports()  # the dry run's check contribution_inbox_gate_old says why
        ledger = load_ledger(directory)  # first: a bad ledger stops the step before any gate verb of the inbox
        plan = make_plan(settings, transport, directory)
        target = dev_dir(settings) if plan.fetch else None
    except PreconditionError:  # LedgerUnreadable and ListingFailed included (the dry run's checks of those names say why)
        return _result("partial", failed=1)
    if plan.adopt:
        for f in plan.adopt:
            ledger[f.name] = f.sha  # the bytes are on dev already (under the name the ledger holds): only the prod delete is left
        try:
            write_ledger(directory, ledger)
        except OSError:
            return _result("partial", failed=len(plan.adopt) + len(plan.fetch))
    pulled = failed = 0
    if plan.fetch:
        tmp_dir = target / TMP_DIR_NAME
        try:
            tmp_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return _result("partial", failed=len(plan.fetch))
        if not _real_dir(tmp_dir):
            return _result("partial", failed=len(plan.fetch))  # a link or a file in its place: never written through
        _sweep(tmp_dir, started)
        for n, batch in enumerate(bugreports._batches(plan.fetch)):
            try:
                verified, bad = bugreports._fetch_batch(transport, batch, target, directory, ledger, run_id, n, target=TARGET, tmp_dir=tmp_dir,
                                                        name_of=dev_name, save_ledger=lambda current: write_ledger(directory, current))
            except PreconditionError:
                verified, bad = [], len(batch)
            pulled += len(verified)
            failed += bad
        with contextlib.suppress(OSError):
            tmp_dir.rmdir()  # empty unless something odd was left behind; a directory either way, never taken by ingestion
    if plan.same_sha:
        received = set(ledger.values())
        adopted = [f for f in plan.same_sha if f.sha in received]
        for f in adopted:
            ledger[f.name] = f.sha
        if adopted:
            try:
                write_ledger(directory, ledger)
            except OSError:
                for f in adopted:
                    ledger.pop(f.name, None)
    deleted, delete_failed = _acknowledge(transport, directory, ledger)
    failed += delete_failed
    return _result("partial" if failed else "done", pulled, deleted, failed)


def _acknowledge(transport: Any, directory: Path, ledger: dict) -> tuple:
    """`delete-verified inbox` of every ledger entry; entries answered `deleted` or `missing` are dropped. Returns `(deleted, failed)`."""
    if not ledger:
        return 0, 0
    statuses = bugreports.delete_statuses(transport, [(sha, name) for name, sha in sorted(ledger.items())], target=TARGET)
    deleted = sum(1 for s in statuses.values() if s == "deleted")
    closed = [name for name, s in statuses.items() if s in ("deleted", "missing")]
    failed = len(ledger) - len(closed)
    if closed:
        for name in closed:
            ledger.pop(name, None)
        with contextlib.suppress(OSError):
            write_ledger(directory, ledger)  # not written: the entries are sent again next time and the gate answers `missing`
    return deleted, failed
