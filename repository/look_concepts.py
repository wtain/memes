"""Data access for concept looks (docs/superpowers/specs/2026-12-23-concept-looks-design.md). Never commits."""
import uuid
from dataclasses import dataclass

import numpy as np
from sqlalchemy import delete, insert, select

from Storage.models import (ConceptImage, ConceptLook, Embedding, Image, ImageStatus, LookSuggestion,
                            LookSuggestionImage, SuggestionState)


@dataclass(frozen=True)
class NewSuggestion:
    image_ids: list[uuid.UUID]
    distances: list[float]
    centre: np.ndarray
    size: int
    share: float
    suggested_name: str | None = None


class LookConceptsRepository:

    def __init__(self, session):
        self.session = session

    async def active_embeddings(self) -> tuple[list[uuid.UUID], np.ndarray]:
        """One CLIP vector per active image, as unit rows."""
        rows = (await self.session.execute(
            select(Embedding.image_id, Embedding.embedding)
            .join(Image, Image.id == Embedding.image_id)
            .where(Image.status == ImageStatus.ACTIVE)
            .distinct(Embedding.image_id)
            .order_by(Embedding.image_id, Embedding.created_at.desc()))).all()
        x = np.array([row.embedding for row in rows], dtype=np.float32).reshape(len(rows), -1 if rows else 512)
        norms = np.linalg.norm(x, axis=1, keepdims=True)
        return [row.image_id for row in rows], x / np.where(norms == 0, 1, norms)

    async def look_circles(self) -> list[tuple[np.ndarray, float]]:
        rows = (await self.session.execute(select(ConceptLook.centre, ConceptLook.possible_max))).all()
        return [(np.array(row.centre, dtype=np.float32), row.possible_max) for row in rows]

    async def dismissed_centres(self) -> list[np.ndarray]:
        rows = (await self.session.execute(
            select(LookSuggestion.centre).where(LookSuggestion.state == SuggestionState.DISMISSED))).scalars().all()
        return [np.array(centre, dtype=np.float32) for centre in rows]

    async def reference_pictures(self) -> list[tuple[str, np.ndarray]]:
        """File name and vector of the older concept system's reference pictures, used to pre-fill names."""
        rows = (await self.session.execute(
            select(ConceptImage.filename, ConceptImage.embedding).where(ConceptImage.embedding.isnot(None)))).all()
        return [(row.filename, np.array(row.embedding, dtype=np.float32)) for row in rows]

    async def replace_pending_suggestions(self, items: list[NewSuggestion]) -> None:
        await self.session.execute(delete(LookSuggestion).where(LookSuggestion.state == SuggestionState.PENDING))
        for item in items:
            suggestion = LookSuggestion(centre=item.centre.tolist(), size=item.size, share=item.share,
                                        suggested_name=item.suggested_name)
            self.session.add(suggestion)
            await self.session.flush()
            await self.session.execute(insert(LookSuggestionImage), [
                {"suggestion_id": suggestion.id, "image_id": image_id, "distance": distance}
                for image_id, distance in zip(item.image_ids, item.distances)])
