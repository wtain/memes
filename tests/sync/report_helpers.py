"""Shared assertion of the sync report tests: does the apply result agree with the plan of its section."""
from sync.report import Section


def plan_vs_result(section: Section, result: dict) -> list:
    """Differences between a section's plan and the apply's result for it (entry name -> ResultEntry): a count that is lower is
    accepted only when the difference is listed under skipped. Returns human-free codes `<entry>:<category>`."""
    diffs = []
    for e in section.entries:
        r = result.get(e.name)
        if r is None:
            diffs.append(f"{e.name}:missing")
            continue
        skipped = sum(len(v) for v in r.skipped.values())
        expect = e.added.n + (e.waiting_for_files["added"].n if "added" in e.waiting_for_files else 0)
        expect_o = e.overwritten.n + (e.waiting_for_files["overwritten"].n if "overwritten" in e.waiting_for_files else 0)
        if r.added + r.overwritten + skipped != expect + expect_o:
            diffs.append(f"{e.name}:count")
        elif r.added > expect or r.overwritten > expect_o:
            diffs.append(f"{e.name}:category")
    return diffs
