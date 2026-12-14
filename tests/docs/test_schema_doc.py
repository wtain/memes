"""docs/schema.md has one row per table of Storage/models.py: a new or removed table fails until the page follows."""
import re
from pathlib import Path

from Storage.models import Base

DOC = Path(__file__).resolve().parents[2] / "docs" / "schema.md"


def documented_tables(markdown: str) -> list[str]:
    """First cell of every table row that is a single backticked name."""
    return re.findall(r"^\|\s*`([a-z0-9_]+)`\s*\|", markdown, re.MULTILINE)


def test_every_table_is_listed_exactly_once():
    documented = documented_tables(DOC.read_text(encoding="utf-8"))

    assert sorted(documented) == sorted(Base.metadata.tables)
