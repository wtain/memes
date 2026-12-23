"""Data access for concept looks (docs/superpowers/specs/2026-12-23-concept-looks-design.md). Never commits."""
import uuid
from dataclasses import dataclass

import numpy as np
from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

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

    # ---- reading, for the review screens ---------------------------------------------------------------------------

    async def pending_suggestions(self, offset: int, limit: int) -> list[LookSuggestion]:
        order = (LookSuggestion.share * func.ln(LookSuggestion.size)).desc()
        return list((await self.session.execute(
            select(LookSuggestion).where(LookSuggestion.state == SuggestionState.PENDING)
            .order_by(order, LookSuggestion.id).offset(offset).limit(limit))).scalars().all())

    async def suggestion_images(self, suggestion_id: int, offset: int, limit: int) -> list:
        """(Image, distance) of the suggestion's images that are still active, nearest the centre first."""
        return (await self.session.execute(
            select(Image, LookSuggestionImage.distance)
            .join(LookSuggestionImage, LookSuggestionImage.image_id == Image.id)
            .where(LookSuggestionImage.suggestion_id == suggestion_id, Image.status == ImageStatus.ACTIVE)
            .order_by(LookSuggestionImage.distance, Image.id).offset(offset).limit(limit))).all()

    async def suggestion_image_count(self, suggestion_id: int) -> int:
        return (await self.session.execute(
            select(func.count()).select_from(LookSuggestionImage)
            .join(Image, Image.id == LookSuggestionImage.image_id)
            .where(LookSuggestionImage.suggestion_id == suggestion_id, Image.status == ImageStatus.ACTIVE))).scalar_one()

    async def concepts(self) -> list[LookConcept]:
        return list((await self.session.execute(
            select(LookConcept).order_by(LookConcept.kind, func.lower(LookConcept.name)))).scalars().all())

    async def name_taken(self, kind: str, name: str, except_id: int | None = None) -> bool:
        query = select(LookConcept.id).where(LookConcept.kind == kind, func.lower(LookConcept.name) == name.lower())
        if except_id is not None:
            query = query.where(LookConcept.id != except_id)
        return (await self.session.execute(query.limit(1))).first() is not None

    async def looks(self, concept_id: int) -> list[ConceptLook]:
        return list((await self.session.execute(
            select(ConceptLook).where(ConceptLook.concept_id == concept_id).order_by(ConceptLook.id))).scalars().all())

    async def decisions(self, concept_id: int) -> list[ConceptDecision]:
        return list((await self.session.execute(
            select(ConceptDecision).where(ConceptDecision.concept_id == concept_id))).scalars().all())

    async def member_counts(self) -> dict[int, dict[str, int]]:
        rows = await self.session.execute(
            select(ConceptMember.concept_id, ConceptMember.level, func.count())
            .group_by(ConceptMember.concept_id, ConceptMember.level))
        counts: dict[int, dict[str, int]] = {}
        for concept_id, level, number in rows:
            counts.setdefault(concept_id, {})[level] = number
        return counts

    async def cover(self, concept_id: int) -> uuid.UUID | None:
        """The approved member nearest its look's centre."""
        return (await self.session.execute(
            select(ConceptMember.image_id)
            .where(ConceptMember.concept_id == concept_id, ConceptMember.level == MemberLevel.APPROVED)
            .order_by(ConceptMember.distance.asc().nulls_last(), ConceptMember.image_id).limit(1))).scalar_one_or_none()

    async def candidates(self, look: ConceptLook, reach: float, offset: int, limit: int, always=()) -> list:
        """(Image, distance) of active images within `reach` of the look's centre, plus the `always` ids, nearest first.
        Exact, not indexed."""
        distance = Embedding.embedding.cosine_distance(look.centre)
        nearest = (select(Embedding.image_id, func.min(distance).label("distance"))
                   .where(or_(distance <= reach, Embedding.image_id.in_(list(always))))
                   .group_by(Embedding.image_id).subquery())
        return (await self.session.execute(
            select(Image, nearest.c.distance).join(nearest, nearest.c.image_id == Image.id)
            .where(Image.status == ImageStatus.ACTIVE)
            .order_by(nearest.c.distance, Image.id).offset(offset).limit(limit))).all()

    async def distances_from(self, look: ConceptLook, image_ids) -> dict[uuid.UUID, float]:
        if not image_ids:
            return {}
        vectors = await self._active_vectors(image_ids)
        centre = np.array(look.centre, dtype=np.float32)
        return {image_id: float(1.0 - centre @ v / (np.linalg.norm(v) * np.linalg.norm(centre)))
                for image_id, v in vectors.items()}

    # ---- writing the owner's review --------------------------------------------------------------------------------

    async def add_concept(self, kind: str, name: str) -> LookConcept:
        concept = LookConcept(kind=kind, name=name)
        self.session.add(concept)
        await self.session.flush()
        return concept

    async def add_look(self, concept_id: int, image_ids, possible_max: float) -> ConceptLook:
        vectors = await self._active_vectors(image_ids)
        mean = np.sum([v / np.linalg.norm(v) for v in vectors.values()], axis=0)
        look = ConceptLook(concept_id=concept_id, centre=(mean / np.linalg.norm(mean)).tolist(),
                           possible_max=possible_max)
        self.session.add(look)
        await self.session.flush()
        return look

    async def usable_images(self, image_ids) -> set[uuid.UUID]:
        """Of the ids, the active images that have a CLIP vector."""
        return set(await self._active_vectors(image_ids))

    async def existing_images(self, image_ids) -> set[uuid.UUID]:
        if not image_ids:
            return set()
        return set((await self.session.execute(select(Image.id).where(Image.id.in_(image_ids)))).scalars().all())

    async def decide(self, concept_id: int, image_ids, verdict: str, look_id: int | None) -> None:
        """The owner's latest decision replaces an earlier one."""
        if not image_ids:
            return
        statement = pg_insert(ConceptDecision).values(
            [{"concept_id": concept_id, "image_id": i, "verdict": verdict, "look_id": look_id} for i in image_ids])
        await self.session.execute(statement.on_conflict_do_update(
            index_elements=["concept_id", "image_id"],
            set_={"verdict": verdict, "look_id": look_id, "decided_at": func.now()}))

    async def delete_look(self, look_id: int) -> None:
        await self.session.execute(delete(ConceptLook).where(ConceptLook.id == look_id))
        await self.session.flush()
