"""The concept-looks review screens (docs/superpowers/specs/2026-12-23-concept-looks-design.md, stage 1). Validates the
owner's input, writes decisions and thresholds, and recalculates the concept. Never commits."""
from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import settings
from repository.look_concepts import LookConceptsRepository
from repository.look_membership import propose_thresholds
from Storage.models import ConceptLook, LookConcept, LookSuggestion, SuggestionState, Verdict

PREVIEW_IMAGES = 12
NAME_LIMIT = 80
_FILTER_SEPARATORS = (",", ":")  # the tag filter splits `facets` on these
REACH_BEYOND = 0.03  # candidates are shown this far past the possible line, so the line can be raised


class LookConceptError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


def _not_found() -> LookConceptError:
    return LookConceptError(404, "not_found")


def _image(row, distance, verdict=None) -> dict:
    return {"id": str(row.id), "filename": row.filename, "width": row.width, "height": row.height,
            "distance": None if distance is None else round(float(distance), 4), "verdict": verdict}


def _cluster_distance() -> float:
    return float(settings.get("CONCEPTS.LOOKS")["cluster_distance"])


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name or len(name) > NAME_LIMIT or any(c in name for c in _FILTER_SEPARATORS):
        raise LookConceptError(422, "invalid_name")
    return name


class LookConceptService:

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = LookConceptsRepository(session)

    # ---- suggestions -----------------------------------------------------------------------------------------------

    async def suggestions(self, offset: int, limit: int) -> dict:
        rows = await self.repo.pending_suggestions(offset, limit + 1)
        items = []
        for row in rows[:limit]:
            images = await self.repo.suggestion_images(row.id, 0, PREVIEW_IMAGES)
            items.append({"id": row.id, "size": row.size, "share": row.share, "suggestedName": row.suggested_name,
                          "imageCount": await self.repo.suggestion_image_count(row.id),
                          "images": [_image(image, distance) for image, distance in images]})
        return {"items": items, "hasMore": len(rows) > limit}

    async def suggestion(self, suggestion_id: int, offset: int, limit: int) -> dict:
        row = await self._suggestion(suggestion_id)
        images = await self.repo.suggestion_images(suggestion_id, offset, limit + 1)
        return {"id": row.id, "size": row.size, "share": row.share, "suggestedName": row.suggested_name,
                "images": [_image(image, distance) for image, distance in images[:limit]],
                "hasMore": len(images) > limit}

    async def dismiss(self, suggestion_id: int) -> None:
        row = await self._suggestion(suggestion_id)
        if row.state == SuggestionState.USED:
            raise LookConceptError(409, "suggestion_used")
        row.state = SuggestionState.DISMISSED
        await self.session.flush()

    # ---- concepts --------------------------------------------------------------------------------------------------

    async def list(self) -> dict:
        counts = await self.repo.member_counts()
        items = []
        for concept in await self.repo.concepts():
            number = counts.get(concept.id, {})
            cover = await self.repo.cover(concept.id)
            items.append({"id": concept.id, "kind": concept.kind, "name": concept.name,
                          "lookCount": len(await self.repo.looks(concept.id)), "approved": number.get("approved", 0),
                          "sure": number.get("sure", 0), "possible": number.get("possible", 0),
                          "coverImageId": str(cover) if cover else None})
        return {"items": items}

    async def detail(self, concept_id: int) -> dict:
        concept = await self._concept(concept_id)
        number = (await self.repo.member_counts()).get(concept_id, {})
        approved: dict[int, int] = {}
        decisions = await self.repo.decisions(concept_id)
        for decision in decisions:
            if decision.verdict == Verdict.APPROVED and decision.look_id is not None:
                approved[decision.look_id] = approved.get(decision.look_id, 0) + 1
        return {"id": concept.id, "kind": concept.kind, "name": concept.name, "approved": number.get("approved", 0),
                "sure": number.get("sure", 0), "possible": number.get("possible", 0),
                "looks": [{"id": look.id, "sureMax": look.sure_max, "possibleMax": look.possible_max,
                           "approvedCount": approved.get(look.id, 0)} for look in await self.repo.looks(concept_id)],
                "rejectedIds": sorted(str(d.image_id) for d in decisions if d.verdict == Verdict.REJECTED)}

    async def create(self, kind: str, name: str, suggestion_id: int, approved: list[uuid.UUID],
                     rejected: list[uuid.UUID]) -> dict:
        name = _clean_name(name)
        if await self.repo.name_taken(kind, name):
            raise LookConceptError(409, "name_taken")
        await self._check_review(suggestion_id, approved, rejected)  # before anything is written
        concept = await self.repo.add_concept(str(kind), name)
        return await self._add_look(concept.id, suggestion_id, approved, rejected)

    async def add_look(self, concept_id: int, suggestion_id: int, approved: list[uuid.UUID],
                       rejected: list[uuid.UUID]) -> dict:
        await self._concept(concept_id)
        await self._check_review(suggestion_id, approved, rejected)
        return await self._add_look(concept_id, suggestion_id, approved, rejected)

    async def rename(self, concept_id: int, name: str) -> dict:
        concept = await self._concept(concept_id)
        name = _clean_name(name)
        if await self.repo.name_taken(concept.kind, name, except_id=concept_id):
            raise LookConceptError(409, "name_taken")
        await self.repo.rename(concept_id, name)
        return await self.detail(concept_id)

    async def delete(self, concept_id: int) -> None:
        await self._concept(concept_id)
        await self.repo.delete(concept_id)

    async def delete_look(self, concept_id: int, look_id: int) -> None:
        await self._look(concept_id, look_id)
        await self.repo.delete_look(look_id)
        await self.repo.recalculate(concept_id)

    # ---- review ----------------------------------------------------------------------------------------------------

    async def candidates(self, concept_id: int, look_id: int, offset: int, limit: int) -> dict:
        look = await self._look(concept_id, look_id)
        reach = max(look.possible_max, _cluster_distance()) + REACH_BEYOND
        decisions = await self.repo.decisions(concept_id)
        # Images approved into this look, or into a look that was deleted, are listed however far they are: otherwise a
        # wrong approval could not be taken back.
        kept = [d.image_id for d in decisions if d.verdict == Verdict.APPROVED and d.look_id in (look_id, None)]
        rows = await self.repo.candidates(look, reach, offset, limit + 1, kept)
        verdicts = {d.image_id: d.verdict for d in decisions}
        own = [d.image_id for d in decisions if d.verdict == Verdict.APPROVED and d.look_id == look_id]
        rejected = [d.image_id for d in decisions if d.verdict == Verdict.REJECTED]
        sure, possible = propose_thresholds(
            list((await self.repo.distances_from(look, own)).values()),
            list((await self.repo.distances_from(look, rejected)).values()))
        return {"items": [_image(image, distance, verdicts.get(image.id)) for image, distance in rows[:limit]],
                "hasMore": len(rows) > limit, "sureMax": look.sure_max, "possibleMax": look.possible_max,
                "proposedSureMax": None if sure is None else round(sure, 4),
                "proposedPossibleMax": None if possible is None else round(possible, 4)}

    async def apply(self, concept_id: int, look_id: int, approved: list[uuid.UUID], rejected: list[uuid.UUID],
                    sure_max: float | None, possible_max: float) -> dict:
        look = await self._look(concept_id, look_id)
        if not 0 <= possible_max <= 2 or (sure_max is not None and not 0 <= sure_max <= possible_max):
            raise LookConceptError(422, "invalid_thresholds")
        await self._decide(concept_id, look_id, approved, rejected)
        look.sure_max, look.possible_max = sure_max, possible_max
        await self.session.flush()
        await self.repo.recalculate(concept_id)
        return await self.detail(concept_id)

    # ---- helpers ---------------------------------------------------------------------------------------------------

    async def _check_review(self, suggestion_id, approved, rejected) -> None:
        if (await self._suggestion(suggestion_id)).state != SuggestionState.PENDING:
            raise LookConceptError(409, "suggestion_used")
        if set(approved) & set(rejected):
            raise LookConceptError(422, "conflicting_decisions")
        if not await self.repo.usable_images(approved):
            raise LookConceptError(422, "no_approved_images")

    async def _add_look(self, concept_id, suggestion_id, approved, rejected) -> dict:
        suggestion = await self._suggestion(suggestion_id)
        usable = await self.repo.usable_images(approved)
        look = await self.repo.add_look(concept_id, list(usable), _cluster_distance())
        await self._decide(concept_id, look.id, approved, rejected)
        suggestion.state = SuggestionState.USED
        await self.session.flush()
        await self.repo.recalculate(concept_id)
        return await self.detail(concept_id)

    async def _decide(self, concept_id, look_id, approved, rejected) -> None:
        if set(approved) & set(rejected):
            raise LookConceptError(422, "conflicting_decisions")
        existing = await self.repo.existing_images([*approved, *rejected])  # a deleted image is skipped
        await self.repo.decide(concept_id, [i for i in dict.fromkeys(approved) if i in existing], Verdict.APPROVED,
                               look_id)
        await self.repo.decide(concept_id, [i for i in dict.fromkeys(rejected) if i in existing], Verdict.REJECTED, None)

    async def _suggestion(self, suggestion_id: int) -> LookSuggestion:
        row = await self.session.get(LookSuggestion, suggestion_id)
        if row is None:
            raise _not_found()
        return row

    async def _concept(self, concept_id: int) -> LookConcept:
        concept = await self.session.get(LookConcept, concept_id, populate_existing=True)
        if concept is None:
            raise _not_found()
        return concept

    async def _look(self, concept_id: int, look_id: int) -> ConceptLook:
        look = await self.session.get(ConceptLook, look_id, populate_existing=True)
        if look is None or look.concept_id != concept_id:
            raise _not_found()
        return look
