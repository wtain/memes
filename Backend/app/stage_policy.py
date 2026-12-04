"""Route policy of the backend, one verdict per (method, full path), and the router machinery that enforces it.

Design: docs/superpowers/specs/2026-11-12-environment-data-sync/2026-11-12-p5-prod-provisioning-and-hardening-design.md (P5a).

Roles (auth A1): docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.

The production backend is this same code base started with APP_STAGE=prod. A verdict is either the minimum role a
route needs (ANON, USER, CONTRIBUTOR, ADMIN; roles in Backend/app/auth/roles.py) or DEV_ONLY. On prod:
- DEV_ONLY answers 404 {"detail": "Not Found"}, exactly what the router answers for a path that does not exist;
- otherwise the gate resolves the caller (`caller_resolver`), stores it on `request.state.caller`, and answers
  401 {"detail": "Not authenticated"} to an anonymous caller and 404 {"detail": "Not Found"} to a signed-in caller
  whose role is below the verdict; a caller with enough role gets the stock handler.
`auth.anonymous_access: browse` lowers every USER verdict to ANON when the routes are built (`effective_verdict`).
The gate is the route itself (`StageRoute.get_route_handler`), not a middleware: the router decides which route
matched, so a literal path declared before a parameter path (`/images/flagged` vs `/images/{image_id}`) cannot
fall through to the parameter route, and a CORS preflight is answered by CORSMiddleware before routing.

With APP_STAGE unset or `dev` nothing here changes behaviour: `get_route_handler` returns the stock handler, nothing
is resolved and `current_caller` returns DEV_CALLER (an admin).

How to add a route: create it on a router made with `make_router(...)` and add one line to ROUTE_POLICY. On prod
a route without a verdict makes the import raise (default deny); on dev `Backend/tests/test_stage_policy.py`
fails instead.
"""
import logging
from functools import lru_cache
from typing import Awaitable, Callable

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from Backend.app.auth.roles import ANONYMOUS_CALLER, DEV_CALLER, Caller, Role
from Backend.app.observability.logfiles import log_sampled
from config.settings import settings
from config.stage import is_prod

ANON = "anon"                  # served on prod to everyone, signed in or not
USER = "user"                  # served on prod to a signed-in user or higher
CONTRIBUTOR = "contributor"    # served on prod to a contributor or an admin
ADMIN = "admin"                # served on prod to an admin
DEV_ONLY = "dev_only"          # 404 on prod (and, for the fully dev-only routers, not even imported there)

MIN_ROLE: dict[str, Role] = {ANON: Role.ANONYMOUS, USER: Role.USER, CONTRIBUTOR: Role.CONTRIBUTOR, ADMIN: Role.ADMIN}

ANONYMOUS_ACCESS_MODES = ("closed", "browse")

API_PREFIX = "/api"      # the prefix main.py includes every router under (a guard test checks it)

# (method, full path including "/api" and the router prefix) -> verdict. One line per route, grouped by file.
ROUTE_POLICY: dict[tuple[str, str], str] = {
    # admin.py
    ("GET", "/api/admin/batches/metrics"): DEV_ONLY,
    ("GET", "/api/admin/batches/names"): DEV_ONLY,
    ("GET", "/api/admin/batches/runs"): DEV_ONLY,
    ("GET", "/api/admin/batches/runs/{run_id}"): DEV_ONLY,
    ("POST", "/api/admin/batches/{batch_name}/run"): DEV_ONLY,
    # admin_discovery.py
    ("GET", "/api/admin/discovery/memes"): DEV_ONLY,
    ("GET", "/api/admin/discovery/misses"): DEV_ONLY,
    ("GET", "/api/admin/discovery/queries"): DEV_ONLY,
    # admin_profiles.py
    ("GET", "/api/admin/profile-coverage"): DEV_ONLY,
    ("GET", "/api/admin/profile-coverage/images"): DEV_ONLY,
    # telemetry.py
    ("POST", "/api/telemetry/pageview"): USER,
    # bug_reports.py
    ("POST", "/api/bug-reports"): USER,
    # comics.py (decision 22: comics are not shipped)
    ("GET", "/api/comics"): DEV_ONLY,
    ("POST", "/api/comics"): DEV_ONLY,
    ("GET", "/api/comics/addability"): DEV_ONLY,
    ("GET", "/api/comics/by-image/{image_id}"): DEV_ONLY,
    ("GET", "/api/comics/candidates"): DEV_ONLY,
    ("POST", "/api/comics/candidates/{candidate_id}/accept"): DEV_ONLY,
    ("POST", "/api/comics/candidates/{candidate_id}/dismiss"): DEV_ONLY,
    ("GET", "/api/comics/{comics_id}"): DEV_ONLY,
    ("PATCH", "/api/comics/{comics_id}"): DEV_ONLY,
    ("DELETE", "/api/comics/{comics_id}"): DEV_ONLY,
    ("POST", "/api/comics/{comics_id}/build"): DEV_ONLY,
    ("POST", "/api/comics/{comics_id}/panels"): DEV_ONLY,
    ("PUT", "/api/comics/{comics_id}/panels/order"): DEV_ONLY,
    ("DELETE", "/api/comics/{comics_id}/panels/{panel_id}"): DEV_ONLY,
    ("GET", "/api/comics/{comics_id}/preview"): DEV_ONLY,
    # concepts.py
    ("GET", "/api/concepts"): USER,
    ("GET", "/api/concepts/for-image"): USER,
    ("GET", "/api/concepts/top-images"): USER,
    ("GET", "/api/concepts/{concept_id}"): USER,
    # diagnostics.py
    ("GET", "/api/diagnostics/capabilities"): ANON,
    ("GET", "/api/diagnostics/health"): ANON,
    ("GET", "/api/diagnostics/statistics"): DEV_ONLY,       # decision 25
    # history.py
    ("GET", "/api/history"): DEV_ONLY,                      # decision 10
    ("POST", "/api/history/{search_id}/not-found"): USER,
    # images.py
    ("GET", "/api/images"): USER,
    ("GET", "/api/images/duplicates"): DEV_ONLY,
    ("POST", "/api/images/duplicates/clusters/{cluster_id}/dismiss"): DEV_ONLY,
    ("GET", "/api/images/duplicates/clusters/{cluster_id}/similarity"): DEV_ONLY,
    ("GET", "/api/images/duplicates/decisions"): DEV_ONLY,
    ("POST", "/api/images/duplicates/pairs/undo-dismiss"): DEV_ONLY,
    ("GET", "/api/images/flagged"): DEV_ONLY,
    ("GET", "/api/images/meme/{image_id}"): USER,
    ("GET", "/api/images/meme/{image_id}/get_flagged"): DEV_ONLY,
    ("GET", "/api/images/meme/{image_id}/impressions"): USER,
    ("PUT", "/api/images/meme/{image_id}/mark_flagged"): DEV_ONLY,
    ("GET", "/api/images/meme/{image_id}/popularity"): USER,
    ("PUT", "/api/images/meme/{image_id}/popularity"): DEV_ONLY,
    ("GET", "/api/images/meme/{image_id}/saves"): USER,
    ("POST", "/api/images/meme/{image_id}/saves"): USER,
    ("PUT", "/api/images/meme/{image_id}/unmark_flagged"): DEV_ONLY,
    ("GET", "/api/images/no-ocr"): DEV_ONLY,
    ("GET", "/api/images/trending"): USER,
    ("GET", "/api/images/untagged"): DEV_ONLY,
    ("GET", "/api/images/{image_id}"): ANON,
    ("PUT", "/api/images/{image_id}/description-note"): DEV_ONLY,
    ("DELETE", "/api/images/{image_id}/description-note"): DEV_ONLY,
    ("GET", "/api/images/{image_id}/descriptions"): USER,
    ("PUT", "/api/images/{image_id}/descriptions/{prompt_key}/approve"): DEV_ONLY,
    ("PUT", "/api/images/{image_id}/descriptions/{prompt_key}/reject"): DEV_ONLY,
    ("GET", "/api/images/{image_id}/similar"): USER,
    # share.py
    ("GET", "/api/share/{image_id}"): ANON,
    # ingestion.py
    ("GET", "/api/ingestion/bulks"): DEV_ONLY,
    ("POST", "/api/ingestion/bulks"): DEV_ONLY,
    ("GET", "/api/ingestion/bulks/{bulk_id}"): DEV_ONLY,
    ("POST", "/api/ingestion/bulks/{bulk_id}/merge"): DEV_ONLY,
    ("GET", "/api/ingestion/clusters/{tier}"): DEV_ONLY,
    ("POST", "/api/ingestion/clusters/{tier}/resolve"): DEV_ONLY,
    ("POST", "/api/ingestion/images/{image_id}/undo-reject"): DEV_ONLY,
    ("GET", "/api/ingestion/pending"): DEV_ONLY,
    ("GET", "/api/ingestion/review/tier_b"): DEV_ONLY,
    ("GET", "/api/ingestion/run"): DEV_ONLY,
    # meme_from_text.py
    ("POST", "/api/meme-from-text/search"): USER,
    ("GET", "/api/meme-from-text/taxonomy"): USER,
    # meme_profiles.py
    ("GET", "/api/meme-from-text/profiles/{image_id}"): DEV_ONLY,
    ("PUT", "/api/meme-from-text/profiles/{image_id}"): DEV_ONLY,
    ("DELETE", "/api/meme-from-text/profiles/{image_id}"): DEV_ONLY,
    ("POST", "/api/meme-from-text/profiles/{image_id}/confirm"): DEV_ONLY,
    # meme_text_ratings.py (decision 24)
    ("GET", "/api/meme-from-text/ratings"): DEV_ONLY,
    ("PUT", "/api/meme-from-text/ratings"): DEV_ONLY,
    ("DELETE", "/api/meme-from-text/ratings"): DEV_ONLY,
    ("DELETE", "/api/meme-from-text/ratings/text"): DEV_ONLY,
    # recommendations.py
    ("GET", "/api/recommendations"): USER,
    # recut.py
    ("GET", "/api/recut/proposals"): DEV_ONLY,
    ("GET", "/api/recut/proposals/{proposal_id}"): DEV_ONLY,
    ("POST", "/api/recut/proposals/{proposal_id}/adjust"): DEV_ONLY,
    ("POST", "/api/recut/proposals/{proposal_id}/approve"): DEV_ONLY,
    ("POST", "/api/recut/proposals/{proposal_id}/reject"): DEV_ONLY,
    ("GET", "/api/recut/stats"): DEV_ONLY,
    # trends.py
    ("GET", "/api/trends/dates"): DEV_ONLY,
    ("GET", "/api/trends/dates/{run_date}/runs"): DEV_ONLY,
    ("GET", "/api/trends/dates/{run_date}/runs/latest"): DEV_ONLY,
    ("GET", "/api/trends/history"): DEV_ONLY,
    ("GET", "/api/trends/runs/{run_id}"): DEV_ONLY,
    # uploads.py
    ("POST", "/api/uploads"): DEV_ONLY,
    # main.py (root router, mounted without a prefix)
    ("GET", "/health"): ANON,
}

# Routers that exist only on dev: main.py neither imports nor mounts them on prod (their modules pull batch code
# the prod image does not carry), so their routes are 404 there because no route matches at all. Their routes also
# carry DEV_ONLY verdicts above, as a second layer in case a module is ever mounted by mistake.
DEV_ONLY_ROUTER_MODULES = frozenset({
    "admin", "admin_discovery", "admin_profiles", "ingestion", "recut", "comics",
    "meme_profiles", "trends", "uploads", "meme_text_ratings",
})


def verdict_for(method: str, full_path: str) -> str | None:
    return ROUTE_POLICY.get((method.upper(), full_path))


def effective_verdict(verdict: str, mode: str | None = None) -> str:
    """The verdict enforced on prod: `auth.anonymous_access` `browse` lowers USER to ANON; `closed` keeps it."""
    if mode is None:
        mode = str(settings.get("auth.anonymous_access", "closed"))
    if mode not in ANONYMOUS_ACCESS_MODES:
        raise RuntimeError(f"auth.anonymous_access must be one of {', '.join(ANONYMOUS_ACCESS_MODES)} (got {mode!r})")
    return ANON if mode == "browse" and verdict == USER else verdict


async def _anonymous(_request: Request) -> Caller:
    return ANONYMOUS_CALLER


# Resolves the caller of a prod request; looked up on every request, so it can be replaced (Task 3 installs the
# session-backed resolver; tests patch it). It may raise an HTTPException (e.g. 403 for a cross-site cookie write).
caller_resolver: Callable[[Request], Awaitable[Caller]] = _anonymous


def current_caller(request: Request) -> Caller:
    """Dependency for handlers: the caller the gate resolved on prod, DEV_CALLER (an admin) on dev."""
    if not is_prod():
        return DEV_CALLER
    return getattr(request.state, "caller", ANONYMOUS_CALLER)


def _log_denied(template: str) -> None:
    """Sampled line for a prod request the gate refuses with 404: the route template only, never the raw path."""
    log_sampled(logging.getLogger(__name__), "denied:" + template, "stage policy denied route=%s", template)


async def _not_found(_request: Request) -> Response:
    # Same status and body the router produces for a path it does not have.
    return JSONResponse({"detail": "Not Found"}, status_code=404)


def _not_authenticated() -> Response:
    return JSONResponse({"detail": "Not authenticated"}, status_code=401)


# Full paths on which at least one method is served on prod (any verdict but DEV_ONLY). A wrong method on such a path
# keeps the router's own answer (405 + Allow); on any other path of ROUTE_POLICY (dev-only everywhere) every method
# answers like a missing path.
SERVED_PATHS = frozenset(path for (_method, path), verdict in ROUTE_POLICY.items() if verdict != DEV_ONLY)


class StageRoute(APIRoute):
    """APIRoute that, on prod, enforces the route's verdict (minimum role or DEV_ONLY); no verdict is an import error.

    `mount_prefix` is the prefix main.py includes the router under; the route itself only knows its path inside
    the router.
    """

    mount_prefix = API_PREFIX

    async def handle(self, scope, receive, send) -> None:
        # The router calls handle() of the first route that matches the path but not the method (a "partial" match) and
        # Route.handle answers 405 + Allow, which would reveal that a dev-only path exists. On prod such a path answers
        # 404 for every method, exactly like a missing one.
        if is_prod() and (self.mount_prefix + self.path) not in SERVED_PATHS \
                and scope["method"] not in (self.methods or ()):
            _log_denied(self.mount_prefix + self.path)
            response = await _not_found(None)
            await response(scope, receive, send)
            return
        await super().handle(scope, receive, send)

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        if not is_prod():
            return super().get_route_handler()
        verdicts = set()
        for method in sorted(self.methods or ()):
            verdict = verdict_for(method, self.mount_prefix + self.path)
            if verdict is None:
                raise RuntimeError(
                    f"route {method} {self.mount_prefix + self.path} has no verdict in Backend/app/stage_policy.py "
                    "(default deny: add a line to ROUTE_POLICY)"
                )
            verdicts.add(verdict)
        if len(verdicts) > 1:
            raise RuntimeError(f"route {self.mount_prefix + self.path} has different verdicts for its methods")
        template = self.mount_prefix + self.path
        verdict = effective_verdict(verdicts.pop())
        if verdict == DEV_ONLY:
            async def denied(request: Request) -> Response:
                _log_denied(template)
                return await _not_found(request)

            return denied
        min_role = MIN_ROLE[verdict]
        stock = super().get_route_handler()

        async def gated(request: Request) -> Response:
            # Inside the route handler, so the router has already chosen this route (no middleware).
            caller = await caller_resolver(request)
            request.state.caller = caller
            if caller.role < min_role:
                if caller.role == Role.ANONYMOUS:
                    return _not_authenticated()
                _log_denied(template)
                return await _not_found(request)
            return await stock(request)

        return gated


@lru_cache(maxsize=None)
def _route_class_for(mount_prefix: str) -> type[StageRoute]:
    if mount_prefix == API_PREFIX:
        return StageRoute
    return type("StageRoute", (StageRoute,), {"mount_prefix": mount_prefix})


def make_router(*, mount_prefix: str = API_PREFIX, **kwargs) -> APIRouter:
    """APIRouter whose routes are StageRoutes. Every router of the backend is created through this factory."""
    if "route_class" in kwargs:
        raise TypeError("make_router sets route_class itself")
    return APIRouter(route_class=_route_class_for(mount_prefix), **kwargs)
