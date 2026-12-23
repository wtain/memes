"""Data access for concept looks (docs/superpowers/specs/2026-12-23-concept-looks-design.md). Never commits."""
import uuid
from dataclasses import dataclass

import numpy as np
from sqlalchemy import delete, insert, or_, select, update

from repository.look_membership import Look, member_level
from Storage.models import (ConceptDecision, ConceptImage, ConceptLook, ConceptMember, Embedding, Image, ImageStatus,
                            ImageTag, LookConcept, LookSuggestion, LookSuggestionImage, MemberLevel, SuggestionState,
                            Verdict)

TAG_SOURCE = "LOOK"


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

    # ---- members and tags of one concept ---------------------------------------------------------------------------

    async def recalculate(self, concept_id: int) -> dict[str, int]:
        """Moves each look's centre to the mean of its approved images, then rebuilds the concept's members and LOOK
        tags from looks and decisions. Returns the member count per level."""
        concept = await self.session.get(LookConcept, concept_id)
        looks = (await self.session.execute(
            select(ConceptLook).where(ConceptLook.concept_id == concept_id).order_by(ConceptLook.id))).scalars().all()
        decisions = (await self.session.execute(
            select(ConceptDecision).where(ConceptDecision.concept_id == concept_id))).scalars().all()
        verdicts = {d.image_id: d.verdict for d in decisions}
        approved = [image_id for image_id, verdict in verdicts.items() if verdict == Verdict.APPROVED]

        distances: dict[uuid.UUID, dict[int, float]] = {}
        for look in looks:
            own = [d.image_id for d in decisions if d.look_id == look.id and d.verdict == Verdict.APPROVED]
            vectors = await self._active_vectors(own)
            if vectors:
                mean = np.sum([v / np.linalg.norm(v) for v in vectors.values()], axis=0)
                look.centre = (mean / np.linalg.norm(mean)).tolist()
                await self.session.flush()
            for image_id, distance in await self._within(look, approved):
                known = distances.setdefault(image_id, {})
                known[look.id] = min(distance, known.get(look.id, distance))

        rules = [Look(look.id, look.sure_max, look.possible_max) for look in looks]
        active = set(distances) | set(await self._active_vectors(approved))
        members = []
        for image_id in active:
            member = member_level(distances.get(image_id, {}), rules, verdicts.get(image_id))
            if member:
                members.append({"concept_id": concept_id, "image_id": image_id, "level": member.level,
                                "distance": member.distance, "look_id": member.look_id})

        await self.session.execute(delete(ConceptMember).where(ConceptMember.concept_id == concept_id))
        await self.session.execute(delete(ImageTag).where(*self._tags_of(concept)))
        if members:
            await self.session.execute(insert(ConceptMember), members)
        tags = [{"image_id": m["image_id"], "key": concept.kind, "value": concept.name, "source": TAG_SOURCE}
                for m in members if m["level"] != MemberLevel.POSSIBLE]
        if tags:
            await self.session.execute(insert(ImageTag), tags)
        await self.session.flush()
        return {level: sum(m["level"] == level for m in members) for level in MemberLevel.ALL}

    async def rename(self, concept_id: int, name: str) -> None:
        concept = await self.session.get(LookConcept, concept_id)
        await self.session.execute(update(ImageTag).where(*self._tags_of(concept)).values(value=name))
        concept.name = name
        await self.session.flush()

    async def delete(self, concept_id: int) -> None:
        concept = await self.session.get(LookConcept, concept_id)
        await self.session.execute(delete(ImageTag).where(*self._tags_of(concept)))
        await self.session.execute(delete(LookConcept).where(LookConcept.id == concept_id))
        await self.session.flush()

    @staticmethod
    def _tags_of(concept):
        return ImageTag.source == TAG_SOURCE, ImageTag.key == concept.kind, ImageTag.value == concept.name

    async def _active_vectors(self, image_ids) -> dict[uuid.UUID, np.ndarray]:
        if not image_ids:
            return {}
        rows = (await self.session.execute(
            select(Embedding.image_id, Embedding.embedding)
            .join(Image, Image.id == Embedding.image_id)
            .where(Image.status == ImageStatus.ACTIVE, Embedding.image_id.in_(image_ids)))).all()
        return {row.image_id: np.array(row.embedding, dtype=np.float32) for row in rows}

    async def _within(self, look, always) -> list[tuple[uuid.UUID, float]]:
        """Active images within the look's possible distance, plus the `always` ids wherever they are. A plain filter,
        so the answer is exact: an ordered vector index scan would be approximate."""
        distance = Embedding.embedding.cosine_distance(look.centre)
        near = distance <= look.possible_max
        rows = (await self.session.execute(
            select(Embedding.image_id, distance.label("distance"))
            .join(Image, Image.id == Embedding.image_id)
            .where(Image.status == ImageStatus.ACTIVE, or_(near, Embedding.image_id.in_(always))))).all()
        return [(row.image_id, float(row.distance)) for row in rows]
