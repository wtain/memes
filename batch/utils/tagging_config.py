"""Whether the environment has a tagging vocabulary (shared by comics_pipeline and ingest_auto_prep)."""
from pathlib import Path

from config.settings import settings

_TAGGING_DIR = Path(__file__).resolve().parents[1] / "data" / "tagging"


def tagging_configured() -> bool:
    """Mirrors what ConceptTagger.load (build_tags_from_ocr) needs: the profile's tags and concepts files. `it` has none."""
    data_dir = Path(settings.get("RULES.TAGGING_DATA_DIR") or _TAGGING_DIR)
    profile = settings.get("GENERAL.TAGGING_PROFILE")
    return (data_dir / f"tags.{profile}.yaml").is_file() and (data_dir / f"concepts.{profile}.yaml").is_file()
