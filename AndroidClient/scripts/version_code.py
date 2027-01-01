#!/usr/bin/env python3
"""The versionCode of a release tag (android-vX.Y.Z or android-debug-vX.Y.Z): X*1000000 + Y*1000 + Z, so it grows with the version.
Used by .github/workflows/android-release.yml; without it every release APK is versionCode 1 and Android refuses the update."""
import re
import sys

MAX_CODE = 2_100_000_000  # Google Play's and Android's practical ceiling


def version_code(tag: str) -> int:
    match = re.fullmatch(r"android-(?:debug-)?v(\d+)\.(\d+)\.(\d+)", tag)
    if not match:
        raise ValueError(f"not a release tag: {tag!r}")
    major, minor, patch = (int(part) for part in match.groups())
    code = major * 1_000_000 + minor * 1_000 + patch
    if minor > 999 or patch > 999 or not 0 < code < MAX_CODE:
        raise ValueError(f"no growing version code for {tag!r}: minor and patch must stay under 1000")
    return code


if __name__ == "__main__":
    try:
        print(version_code(sys.argv[1] if len(sys.argv) == 2 else ""))
    except ValueError as exc:
        sys.exit(str(exc))
