import os
from datetime import timedelta

from config.stage import is_prod

ONE_YEAR = int(timedelta(days=365).total_seconds())
ONE_DAY = int(timedelta(days=1).total_seconds())


def image_cache_headers() -> dict[str, str]:
    """On prod a day, then revalidated: a meme that is hidden (#343) must stop being shown from caches."""
    if is_prod():
        return {"Cache-Control": f"public, max-age={ONE_DAY}"}
    return {
        "Cache-Control": f"public, max-age={ONE_YEAR}, immutable",
    }


def image_etag(stat_result: os.stat_result) -> str:
    return f'"{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}"'


def not_modified(if_none_match: str | None, etag: str) -> bool:
    """RFC 9110 If-None-Match: `*`, or any listed tag equal to `etag` under weak comparison."""
    if not if_none_match:
        return False
    tags = [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
    return "*" in tags or etag in tags


def no_cache_headers() -> dict[str, str]:
    """Disable caching for frequently changing data."""
    return {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }
