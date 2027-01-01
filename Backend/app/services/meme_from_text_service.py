"""Meme-from-text service: runs the pipeline and hydrates the response (P4 spec, decisions 2 and 9)."""
import time
from typing import Optional

from Backend.app.types.generated.memefromtextrequest import Schema as MemeFromTextRequest
from Backend.app.types.generated.memefromtextresponse import Schema as MemeFromTextResponse
from repository.hidden_images import apply_hidden
from repository.search_outcomes import outcomes_enabled
from parse.language import guess_language
from parse.parser import normalise_text
from parse.prompt import PARSER_VERSION
from retrieval.model import Filters
from retrieval.query_hash import normalised_query
from retrieval.pipeline import MemeFromTextPipeline, SearchRequest
from retrieval.tools import facets_list, result_item_dict
from taxonomy.loader import load

UNAVAILABLE_META = {"available": False, "parseMs": 0, "embedMs": 0, "retrievalMs": 0, "candidates": 0,
                    "cacheHit": False, "parserVersion": PARSER_VERSION, "model": ""}


def _plain(value):
    """The generated models use str-subclass enums for enum fields; tolerate a plain string too."""
    return getattr(value, "value", value)


def _filters(request: MemeFromTextRequest) -> Filters:
    raw = request.filters
    if raw is None:
        return Filters()
    axes = {axis: tuple(getattr(value, "root", value) for value in getattr(raw, axis) or ()) for axis in ("emotion", "stance", "topic", "tone")
            if getattr(raw, axis)}
    tags: dict[str, list[str]] = {}
    for pair in raw.tags or []:
        tags.setdefault(pair.key, []).append(pair.value)
    return Filters(axes=axes, tags={key: tuple(values) for key, values in tags.items()})


AXES = ("emotion", "stance", "topic", "tone")


def _has_filters(raw) -> bool:
    return raw is not None and any(getattr(raw, name, None) for name in (*AXES, "tags"))


def _is_fresh_message(request: MemeFromTextRequest) -> bool:
    """A new message: not a page of "Show more", not an edited reading, not a filter toggle."""
    return not request.cursor and request.profile is None and not _has_filters(request.filters)


def _history_fields(request: MemeFromTextRequest, result, item_count: int, user_agent: str, max_chars: int) -> dict:
    profile = result.profile or {}
    meta = result.meta or {}
    return {
        "kind": "meme_text",
        "query": normalised_query(request.text, max_chars),
        "client": "android" if "okhttp" in user_agent.lower() else "web",
        "result_count": item_count,
        "tags": [(axis, entry["key"]) for axis in AXES for entry in profile.get(axis) or []],
        "language": profile.get("language"),
        "query_hash": meta.get("queryHash"),
        "situation": profile.get("situation"),
        "degraded": result.degraded,
        "fallback": None if result.fallback in (None, "none") else result.fallback,
        "parse_ms": meta.get("parseMs"),
        "retrieval_ms": meta.get("retrievalMs"),
    }


def _record_total(started: float) -> None:
    from Backend.app.observability import enabled
    if enabled():
        try:
            from Backend.app.observability.metrics import record_search
            record_search("meme_from_text", "total", time.perf_counter() - started)
        except Exception:
            pass


def _record_outcome(meta, fallback, cursor=None) -> None:
    """Stage timings come from the pipeline's own meta (never re-timed; a cache hit carries zeros, so it adds no stage sample).

    A degraded answer is counted once per fresh message: a cache hit or a "Show more" page (the request carries a cursor) replays
    an answer already counted, so it adds no degraded sample."""
    from Backend.app.observability import enabled
    if not enabled():
        return
    try:
        from Backend.app.observability.metrics import record_search, record_search_degraded
        cache_hit = isinstance(meta, dict) and bool(meta.get("cacheHit"))
        if isinstance(meta, dict) and not cache_hit:
            for stage, key in (("parse", "parseMs"), ("embed", "embedMs"), ("retrieve", "retrievalMs")):
                value = meta.get(key)
                if isinstance(value, (int, float)):
                    record_search("meme_from_text", stage, value / 1000.0)
        if not cache_hit and not cursor:
            record_search_degraded(fallback)
    except Exception:
        pass


class MemeFromTextService:
    def __init__(self, pipeline: Optional[MemeFromTextPipeline], retrieval_repository, image_repository,
                 history_recorder=None, max_chars: Optional[int] = None, impression_recorder=None):
        if history_recorder is not None and max_chars is None:
            raise ValueError("max_chars is required when a history recorder is set")
        self.history_recorder = history_recorder
        self.impression_recorder = impression_recorder
        self.max_chars = max_chars
        self.pipeline = pipeline
        self.retrieval_repository = retrieval_repository
        self.image_repository = image_repository

    async def search(self, request: MemeFromTextRequest, user_agent: str = "") -> MemeFromTextResponse:
        started = time.perf_counter()
        try:
            return await self._search(request, user_agent)
        finally:
            _record_total(started)

    async def _search(self, request: MemeFromTextRequest, user_agent: str = "") -> MemeFromTextResponse:
        if self.pipeline is None:
            # No parser on this environment (`it`): the feature is off, not degraded, so nothing is counted.
            return self._unavailable(request)
        search_request = SearchRequest(
            text=request.text,
            language_hint=_plain(request.languageHint),
            profile=request.profile.model_dump(mode="json", exclude_none=True) if request.profile is not None else None,
            filters=_filters(request), cursor=request.cursor, limit=request.limit)
        result = await self.pipeline.search(search_request, self.retrieval_repository)
        _record_outcome(result.meta, result.fallback, request.cursor)
        items = [result_item_dict(item) for item in result.items]
        image_ids = await self._hydrate(items)
        search_history_id = None
        if self.history_recorder is not None and _is_fresh_message(request):
            try:
                search_history_id = await self.history_recorder(
                    **_history_fields(request, result, len(items), user_agent, self.max_chars))
            except Exception:
                pass
        if self.impression_recorder is not None:
            await self.impression_recorder("reply", image_ids, search_history_id)
        payload = {
            "items": items, "facets": facets_list(result.facets), "hasNext": result.has_next,
            "profile": result.profile, "degraded": result.degraded, "fallback": result.fallback, "meta": result.meta,
        }
        if result.next_cursor:
            payload["nextCursor"] = result.next_cursor
        if search_history_id is not None and outcomes_enabled():
            payload["searchId"] = str(search_history_id)
        return MemeFromTextResponse.model_validate(payload)

    async def _hydrate(self, items: list[dict]) -> list[str]:
        """Replace each item's `imageId` by the `meme` object (filename, flagged, OCR text, tags) and return the ids kept.

        On prod an image hidden between the pipeline's answer and this read (#343) has no basics row: its item is removed.
        A cached answer has already forgotten the memes hidden since it was computed (`withdrawn_ids`)."""
        ids = {item["imageId"] for item in items}
        basics = await self.retrieval_repository.load_basics(ids) if ids else {}
        if apply_hidden():
            items[:] = [item for item in items if item["imageId"] in basics]
        kept = [item["imageId"] for item in items]
        ids = set(kept)
        texts: dict[str, list[str]] = {}
        tags: dict[str, list[dict]] = {}
        if ids:
            for row in await self.image_repository.get_texts(ids):
                texts.setdefault(str(row.image_id), []).append(f"{row.text} ({row.confidence})")
            for image_id, key, value, source in await self.image_repository.get_tags(ids):
                tags.setdefault(str(image_id), []).append(
                    {"name": value, "category": key, "score": 1, "source": source})
        for item in items:
            image_id = item.pop("imageId")
            filename, flagged = basics.get(image_id, (None, False))
            meme = {"id": image_id, "imageUrl": f"/api/images/{image_id}", "text": texts.get(image_id, []),
                    "tags": tags.get(image_id, []), "flagged": flagged}
            if filename is not None:
                meme["originalFileName"] = filename
            if item.get("clusterId") is not None:
                meme["clusterId"] = item["clusterId"]
            item["meme"] = meme
            for key in ("clusterId", "clusterSize"):
                if item.get(key) is None:
                    item.pop(key, None)
        return kept

    def _unavailable(self, request: MemeFromTextRequest) -> MemeFromTextResponse:
        tax = load()
        language = _plain(request.languageHint) or guess_language(normalise_text(request.text, 600))
        profile = {"taxonomyVersion": tax.version, "language": language, "parserVersion": PARSER_VERSION,
                   "degraded": True, "emotion": [], "stance": [], "topic": [], "tone": []}
        return MemeFromTextResponse.model_validate({
            "items": [], "facets": [], "hasNext": False, "profile": profile, "degraded": True,
            "fallback": "unavailable", "meta": dict(UNAVAILABLE_META)})
