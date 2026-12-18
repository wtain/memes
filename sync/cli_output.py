"""Writing a sync tool's report to its run folder and echoing it: shared by the pull, promote and files promote commands."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sync import report
from sync.config import SyncSettings


def emit(doc: report.Document, folder: Path, args: argparse.Namespace, settings: SyncSettings, out, echo: bool = True) -> None:
    sink = getattr(args, "document_sink", None)  # sync.run collects each child's document for the combined report
    if sink is not None:
        sink(doc)
    top = args.top if args.top is not None else int(settings.get("report.top_n", report.DEFAULT_TOP_N))
    max_ids = int(settings.get("report.max_ids", report.DEFAULT_MAX_IDS))
    json_copy = args.json_path if args.json_path not in (None, "-") else None
    written = report.write_report(doc, folder, top_n=top, max_ids=max_ids, json_copy=json_copy)
    if not echo:
        return
    if args.json_path == "-":
        out.write(report.render_json(doc, max_ids))
    else:
        out.write(written["summary"])


def failed_report(tool: str, settings: SyncSettings, args: argparse.Namespace, run_id, folder: Path,
                  handshake=(), preconditions=(), out=None) -> None:
    """The report of a command that stopped before it had a plan."""
    doc = report.Document(env=settings.env, run_id=run_id, tool=tool, dry=not args.apply, handshake=list(handshake),
                          preconditions=list(preconditions))
    emit(doc, folder, args, settings, out or sys.stdout)
