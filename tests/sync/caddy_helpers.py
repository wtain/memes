"""The production Caddyfile as Caddy reads it: deploy/prod/edge/Caddyfile with its `import snippets.caddy` line replaced by the shared
snippet file (quiet_log, memes_site), which the staging Caddyfile imports too. Text guards read this expanded text, and the container
tests mount both files, like deploy/prod/edge/compose.yaml does."""
from pathlib import Path

EDGE = Path(__file__).resolve().parents[2] / "deploy" / "prod" / "edge"
CADDYFILE = EDGE / "Caddyfile"
SNIPPETS = EDGE / "snippets.caddy"
IMPORT_BLOCK = ("# The snippets quiet_log and memes_site are in snippets.caddy (shared with the staging Caddyfile, "
                "deploy/staging/edge/Caddyfile).\nimport snippets.caddy\n")


def effective_prod_caddyfile() -> str:
    text = CADDYFILE.read_text(encoding="utf-8")
    assert text.count(IMPORT_BLOCK) == 1, "the prod Caddyfile imports snippets.caddy exactly once"
    return text.replace(IMPORT_BLOCK, SNIPPETS.read_text(encoding="utf-8"))


def caddy_mounts(sites: Path | None = None) -> list[str]:
    """docker run -v arguments that mount the prod Caddyfile and its snippet file like the edge compose file does."""
    mounts = ["-v", f"{CADDYFILE}:/etc/caddy/Caddyfile:ro", "-v", f"{SNIPPETS}:/etc/caddy/snippets.caddy:ro"]
    if sites is not None:
        mounts += ["-v", f"{sites}:/etc/caddy/sites.d:ro"]
    return mounts
