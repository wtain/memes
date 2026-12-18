"""The contributor-upload limits live in four places that must agree (A8 Task 4, F1); no database, no network.

- backend: environments/settings.prod.yaml  contributions.upload_max_body_mb / upload_max_files
- edge:    deploy/prod/edge/snippets.caddy   max_size <n>MiB on /api/contributions/uploads
- web:     Frontend/memes-frontend/src/upload/batches.ts   CONTRIBUTIONS_UPLOAD_MAX_FILES / _MAX_BODY_BYTES
- phone:   AndroidClient/.../data/sync/ProdBatch.kt        PROD_MAX_FILES / PROD_MAX_BODY_BYTES

The floor: one 20 MiB photo (the phone's per-file limit) plus the multipart framing must fit in one request, otherwise album sync never
finishes on such a photo. Lowering a limit means changing all four and shipping a new web build and APK
(docs/superpowers/reviews/2026-12-06-a6-uploads-acceptance.md, item 17).
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
FLOOR_BYTES = 20 * 1024 * 1024 + 2048


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _backend() -> tuple[int, int]:
    cfg = yaml.safe_load(_text("environments/settings.prod.yaml"))["contributions"]
    return int(cfg["upload_max_body_mb"]) * 1024 * 1024, int(cfg["upload_max_files"])


def _edge() -> int:
    caddy = _text("deploy/prod/edge/snippets.caddy")
    code = "\n".join(line for line in caddy.splitlines() if not line.lstrip().startswith("#"))
    block = re.search(r"handle /api/contributions/uploads\s*\{.*?max_size\s+(\d+)MiB", code, re.S)
    assert block, "no max_size <n>MiB found for /api/contributions/uploads in snippets.caddy"
    return int(block.group(1)) * 1024 * 1024


def _web() -> tuple[int, int]:
    ts = _text("Frontend/memes-frontend/src/upload/batches.ts")
    files = re.search(r"CONTRIBUTIONS_UPLOAD_MAX_FILES\s*=\s*(\d+)", ts)
    body = re.search(r"CONTRIBUTIONS_UPLOAD_MAX_BODY_BYTES\s*=\s*(\d+)\s*\*\s*1024\s*\*\s*1024", ts)
    assert files and body, "web constants not found"
    return int(body.group(1)) * 1024 * 1024, int(files.group(1))


def _phone() -> tuple[int, int]:
    kt = _text("AndroidClient/app/src/main/java/com/memebrowser/app/data/sync/ProdBatch.kt")
    files = re.search(r"PROD_MAX_FILES\s*=\s*(\d+)", kt)
    body = re.search(r"PROD_MAX_BODY_BYTES\s*=\s*([\d_]+)L", kt)
    assert files and body, "phone constants not found"
    return int(body.group(1).replace("_", "")), int(files.group(1))


def test_the_four_upload_limits_agree() -> None:
    backend_body, backend_files = _backend()
    assert _edge() == backend_body
    web_body, web_files = _web()
    phone_body, phone_files = _phone()
    assert web_body == backend_body
    assert phone_body == backend_body
    assert web_files == backend_files
    assert phone_files == backend_files


def test_no_environment_file_overrides_the_upload_limits() -> None:
    """config/settings.py layers settings.<env>.prod.yaml over settings.prod.yaml: an override there would pass the test above unseen."""
    for path in sorted((ROOT / "environments").glob("settings.*.prod.yaml")):
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        keys = set((cfg.get("contributions") or {}))
        assert not {k for k in keys if k.startswith("upload_max_")}, f"{path.name} overrides an upload limit"


def test_the_body_limit_stays_above_one_large_photo() -> None:
    backend_body, backend_files = _backend()
    assert backend_body >= FLOOR_BYTES
    assert backend_files >= 1
