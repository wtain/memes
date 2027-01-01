"""Route policy of the backend, one verdict per (method, full path), and the router machinery that enforces it.

Design: docs/superpowers/specs/2026-11-12-environment-data-sync/2026-11-12-p5-prod-provisioning-and-hardening-design.md (P5a).

Roles (auth A1): docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.

The production backend is this same code base started with APP_STAGE=prod. A verdict is either the minimum role a
route needs (ANON, USER, CONTRIBUTOR, ADMIN; roles in Backend/app/auth/roles.py), GUEST or DEV_ONLY. On prod:
- DEV_ONLY answers 404 {"detail": "Not Found"}, exactly what the router answers for a path that does not exist;
- otherwise the gate first applies the database-free CSRF origin rule (`sessions.check_origin`, 403 "Bad origin"
  for a cross-site cookie write) on every route, ANON included. On a route needing a role it then resolves the caller
  (`caller_resolver`), stores it on `request.state.caller`, and answers 401 {"detail": "Not authenticated"} to an
  anonymous caller and 404 {"detail": "Not Found"} to a signed-in caller whose role is below the verdict; a caller
  with enough role gets the stock handler. On an ANON route the gate does not look the session up: the async
  dependency `current_caller` resolves it on first use (ruling R9), so an image request with a cookie costs no query.
- GUEST (docs/superpowers/specs/2026-12-29-guest-access-design.md) is USER while `auth.anonymous_access` is `closed`. With
  `guest` it is open to anonymous callers too, and the gate still resolves the caller (R9 does not apply): a signed-in one
  passes as on a USER route, an anonymous one (no token, or one without a live session) is marked in `abuse.current_guest`
  and charged one `guest_read` (429 over the limit). A failed lookup stays 503. A guest request the handler answers is
  counted in `guest_requests_total` (a refusal by either guest limit, or a handler that raises, is not).
The mode is read once, the first time a route's verdict is looked up (at import on prod), and memoised with the verdict.
A wrong method on a served path answers like the gate for a caller below the path's lowest role, else 405 + Allow; guest
mode changes nothing there (an anonymous caller gets 401 on a GUEST path).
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

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from Backend.app.auth.roles import DEV_CALLER, Caller, Role
from Backend.app.observability.logfiles import log_sampled
from Backend.app.services import abuse
from config.settings import settings
from config.stage import is_prod

ANON = "anon"                  # served on prod to everyone, signed in or not
GUEST = "guest"                # USER, or with auth.anonymous_access: guest also open to anonymous callers under guest limits
USER = "user"                  # served on prod to a signed-in user or higher
CONTRIBUTOR = "contributor"    # served on prod to a contributor or an admin
ADMIN = "admin"                # served on prod to an admin
DEV_ONLY = "dev_only"          # 404 on prod (and, for the fully dev-only routers, not even imported there)

MIN_ROLE: dict[str, Role] = {ANON: Role.ANONYMOUS, USER: Role.USER, CONTRIBUTOR: Role.CONTRIBUTOR, ADMIN: Role.ADMIN}

ANONYMOUS_ACCESS_MODES = ("closed", "guest")

API_PREFIX = "/api"      # the prefix main.py includes every router under (a guard test checks it)

# (method, full path including "/api" and the router prefix) -> verdict. One line per route, grouped by file.
ROUTE_POLICY: dict[tuple[str, str], str] = {
    # auth.py (sign-in; the caller is resolved lazily, only by logout and me)
    ("GET", "/api/auth/login/google"): ANON,
    ("GET", "/api/auth/callback/google"): ANON,
    ("POST", "/api/auth/token/google"): ANON,
    ("GET", "/api/auth/nonce"): ANON,
    ("POST", "/api/auth/logout"): ANON,
    ("GET", "/api/auth/me"): ANON,
    # people.py (auth A2; on dev the GETs read the pulled users and every POST answers 409 people_are_managed_on_prod)
    ("GET", "/api/people/users"): ADMIN,
    ("GET", "/api/people/invites"): ADMIN,
    ("POST", "/api/people/invites"): ADMIN,
    ("POST", "/api/people/invites/{invite_id}/revoke"): ADMIN,
    ("POST", "/api/people/users/{user_id}/role"): ADMIN,
    ("POST", "/api/people/users/{user_id}/disable"): ADMIN,
    ("POST", "/api/people/users/{user_id}/enable"): ADMIN,
    ("POST", "/api/people/users/{user_id}/revoke-sessions"): ADMIN,
    # contributions.py (auth A4; on dev the POSTs answer 409 contributions_are_made_on_prod, mine is empty, context is the live note)
    ("POST", "/api/contributions/notes"): CONTRIBUTOR,
    ("POST", "/api/contributions/flags"): CONTRIBUTOR,
    ("POST", "/api/contributions/{contribution_id}/withdraw"): CONTRIBUTOR,
    ("GET", "/api/contributions/mine"): CONTRIBUTOR,
    ("GET", "/api/contributions/context/{image_id}"): CONTRIBUTOR,
    ("POST", "/api/contributions/uploads"): CONTRIBUTOR,   # auth A6: files into the prod contributions inbox (dev: 409)
    # hidden_images.py (#343 takedown switch; on dev both POSTs answer 409 memes_are_hidden_on_prod)
    ("GET", "/api/hidden-images"): ADMIN,
    ("GET", "/api/hidden-images/{image_id}/image"): ADMIN,
    ("POST", "/api/images/meme/{image_id}/hide"): ADMIN,
    ("POST", "/api/images/meme/{image_id}/unhide"): ADMIN,
    # admin.py
    ("GET", "/api/admin/batches/metrics"): DEV_ONLY,
    ("GET", "/api/admin/batches/names"): DEV_ONLY,
    ("GET", "/api/admin/batches/runs"): DEV_ONLY,
    ("GET", "/api/admin/batches/runs/{run_id}"): DEV_ONLY,
    ("POST", "/api/admin/batches/{batch_name}/run"): DEV_ONLY,
    # admin_contributions.py (auth A5: the owner's review of pulled contributions)
    ("GET", "/api/admin/contributions"): DEV_ONLY,
    ("GET", "/api/admin/contributions/contributors"): DEV_ONLY,
    ("POST", "/api/admin/contributions/{contribution_id}/decide"): DEV_ONLY,
    # admin_discovery.py
    ("GET", "/api/admin/discovery/memes"): DEV_ONLY,
    ("GET", "/api/admin/discovery/misses"): DEV_ONLY,
    ("GET", "/api/admin/discovery/queries"): DEV_ONLY,
    # admin_profiles.py
    ("GET", "/api/admin/profile-coverage"): DEV_ONLY,
    ("GET", "/api/admin/profile-coverage/images"): DEV_ONLY,
    # telemetry.py
    ("POST", "/api/telemetry/pageview"): GUEST,
    # bug_reports.py
    ("POST", "/api/bug-reports"): USER,
    # look_concepts.py (concept looks stage 1: reviewed and edited on dev only)
    ("GET", "/api/look-concepts"): DEV_ONLY,
    ("POST", "/api/look-concepts"): DEV_ONLY,
    ("GET", "/api/look-concepts/suggestions"): DEV_ONLY,
    ("GET", "/api/look-concepts/suggestions/{suggestion_id}"): DEV_ONLY,
    ("POST", "/api/look-concepts/suggestions/{suggestion_id}/dismiss"): DEV_ONLY,
    ("GET", "/api/look-concepts/{concept_id}"): DEV_ONLY,
    ("PATCH", "/api/look-concepts/{concept_id}"): DEV_ONLY,
    ("DELETE", "/api/look-concepts/{concept_id}"): DEV_ONLY,
    ("POST", "/api/look-concepts/{concept_id}/looks"): DEV_ONLY,
    ("DELETE", "/api/look-concepts/{concept_id}/looks/{look_id}"): DEV_ONLY,
    ("GET", "/api/look-concepts/{concept_id}/looks/{look_id}/candidates"): DEV_ONLY,
    ("POST", "/api/look-concepts/{concept_id}/looks/{look_id}/apply"): DEV_ONLY,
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
    ("GET", "/api/concepts"): GUEST,
    ("GET", "/api/concepts/for-image"): GUEST,
    ("GET", "/api/concepts/top-images"): GUEST,
    ("GET", "/api/concepts/{concept_id}"): GUEST,
    # diagnostics.py
    ("GET", "/api/diagnostics/capabilities"): ANON,
    ("GET", "/api/diagnostics/health"): ANON,
    ("GET", "/api/diagnostics/statistics"): DEV_ONLY,       # decision 25
    # history.py
    ("GET", "/api/history"): DEV_ONLY,                      # decision 10
    ("POST", "/api/history/{search_id}/not-found"): USER,
    # images.py
    ("GET", "/api/images"): GUEST,
    ("GET", "/api/images/duplicates"): DEV_ONLY,
    ("POST", "/api/images/duplicates/clusters/{cluster_id}/dismiss"): DEV_ONLY,
    ("GET", "/api/images/duplicates/clusters/{cluster_id}/similarity"): DEV_ONLY,
    ("GET", "/api/images/duplicates/decisions"): DEV_ONLY,
    ("POST", "/api/images/duplicates/pairs/undo-dismiss"): DEV_ONLY,
    ("GET", "/api/images/flagged"): DEV_ONLY,
    ("GET", "/api/images/meme/{image_id}"): GUEST,
    ("GET", "/api/images/meme/{image_id}/get_flagged"): DEV_ONLY,
    ("GET", "/api/images/meme/{image_id}/impressions"): GUEST,
    ("PUT", "/api/images/meme/{image_id}/mark_flagged"): DEV_ONLY,
    ("GET", "/api/images/meme/{image_id}/popularity"): GUEST,
    ("PUT", "/api/images/meme/{image_id}/popularity"): DEV_ONLY,
    ("GET", "/api/images/meme/{image_id}/saves"): GUEST,
    ("POST", "/api/images/meme/{image_id}/saves"): USER,
    ("PUT", "/api/images/meme/{image_id}/unmark_flagged"): DEV_ONLY,
    ("GET", "/api/images/no-ocr"): DEV_ONLY,
    ("GET", "/api/images/trending"): GUEST,
    ("GET", "/api/images/untagged"): DEV_ONLY,
    ("GET", "/api/images/{image_id}"): ANON,
    ("PUT", "/api/images/{image_id}/description-note"): DEV_ONLY,
    ("DELETE", "/api/images/{image_id}/description-note"): DEV_ONLY,
    ("GET", "/api/images/{image_id}/descriptions"): GUEST,
    ("PUT", "/api/images/{image_id}/descriptions/{prompt_key}/approve"): DEV_ONLY,
    ("PUT", "/api/images/{image_id}/descriptions/{prompt_key}/reject"): DEV_ONLY,
    ("GET", "/api/images/{image_id}/similar"): GUEST,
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
    ("GET", "/api/recommendations"): GUEST,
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
    "admin", "admin_contributions", "admin_discovery", "admin_profiles", "ingestion", "recut", "comics",
    "meme_profiles", "trends", "uploads", "meme_text_ratings", "look_concepts",
})


def verdict_for(method: str, full_path: str) -> str | None:
    return ROUTE_POLICY.get((method.upper(), full_path))


def _check_mode(mode: str) -> str:
    if mode not in ANONYMOUS_ACCESS_MODES:
        raise RuntimeError(f"auth.anonymous_access must be one of {', '.join(ANONYMOUS_ACCESS_MODES)} (got {mode!r})")
    return mode


def anonymous_access() -> str:
    """The configured `auth.anonymous_access` mode (default closed); RuntimeError for an unknown value."""
    return _check_mode(str(settings.get("auth.anonymous_access", "closed")))


def effective_verdict(verdict: str, mode: str | None = None) -> str:
    """The verdict enforced on prod: GUEST is ANON with `auth.anonymous_access: guest`, else USER; any other is itself."""
    mode = anonymous_access() if mode is None else _check_mode(mode)
    if verdict == GUEST:
        return ANON if mode == "guest" else USER
    return verdict


async def _session_resolver(request: Request) -> Caller:
    """The session-backed resolver (Backend/app/auth/caller.py), imported on first use.

    Installed here, as the module's default, so no prod process can serve a gated route without it (nothing has to
    remember to install it). The import is lazy because caller.py pulls the database layer and the auth repository,
    while this module is imported by every router: importing them here would tie every router import to them.
    """
    from Backend.app.auth.caller import resolve_caller

    return await resolve_caller(request)


# Resolves the caller of a prod request; looked up on every request, so tests can replace it. It may raise an
# HTTPException (403 {"detail": "Bad origin"} for a cross-site cookie write); any other exception becomes a 503.
caller_resolver: Callable[[Request], Awaitable[Caller]] = _session_resolver


def _template_of(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "mount_prefix", "") + getattr(route, "path", "?")


async def _resolve(request: Request, template: str) -> Caller:
    """The caller of a prod request, resolved once per request and cached on `request.state.caller`.

    A resolver failure other than an HTTPException (the database is down, ...) becomes 503 {"detail": "Service
    unavailable"}: the request carried a token whose session cannot be checked, so it is neither served as that user nor
    downgraded to anonymous (a 401 would make a client drop a session that is still valid).
    """
    cached = getattr(request.state, "caller", None)
    if cached is not None:
        return cached
    try:
        caller = await caller_resolver(request)
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger(__name__).warning("caller resolution failed route=%s type=%s", template, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service unavailable") from None
    request.state.caller = caller
    return caller


async def current_caller(request: Request) -> Caller:
    """Dependency for handlers: the caller on prod (resolved by the gate, or here on first use), DEV_CALLER on dev.

    On a route needing a role the gate has already resolved it; on an ANON route this is the first and only lookup.
    """
    if not is_prod():
        return DEV_CALLER
    from Backend.app.auth.sessions import check_origin

    check_origin(request, request.method)   # already done by the gate; cheap, and keeps this safe on its own
    return await _resolve(request, _template_of(request))


def _log_denied(template: str) -> None:
    """Sampled line for a prod request the gate refuses with 404: the route template only, never the raw path."""
    log_sampled(logging.getLogger(__name__), "denied:" + template, "stage policy denied route=%s", template)


async def _not_found(_request: Request) -> Response:
    # Same status and body the router produces for a path it does not have.
    return JSONResponse({"detail": "Not Found"}, status_code=404)


def _not_authenticated() -> Response:
    return JSONResponse({"detail": "Not authenticated"}, status_code=401)


# Full paths on which at least one method is served on prod (any verdict but DEV_ONLY). A wrong method on such a path
# answers like the gate for a caller below the path's lowest role, else the router's own 405 + Allow; on any other path
# of ROUTE_POLICY (dev-only everywhere) every method answers like a missing path.
SERVED_PATHS = frozenset(path for (_method, path), verdict in ROUTE_POLICY.items() if verdict != DEV_ONLY)


# FastAPI rebuilds an included route's handler on every request (APIRoute.handle calls get_route_handler), so the
# verdict lookups are memoised: computed once per route template, reading ROUTE_POLICY and auth.anonymous_access the
# first time. A missing verdict raises and is not cached (default deny).
@lru_cache(maxsize=None)
def _route_verdict(template: str, methods: tuple[str, ...]) -> str:
    """The ROUTE_POLICY verdict of the route (template, methods), before `effective_verdict`."""
    verdicts = set()
    for method in methods:
        verdict = verdict_for(method, template)
        if verdict is None:
            raise RuntimeError(
                f"route {method} {template} has no verdict in Backend/app/stage_policy.py "
                "(default deny: add a line to ROUTE_POLICY)"
            )
        verdicts.add(verdict)
    if len(verdicts) > 1:
        raise RuntimeError(f"route {template} has different verdicts for its methods")
    return verdicts.pop()


@lru_cache(maxsize=None)
def _route_min_role(template: str, methods: tuple[str, ...]) -> Role | None:
    """Minimum role of the route (template, methods) on prod; None for DEV_ONLY."""
    verdict = effective_verdict(_route_verdict(template, methods))
    return None if verdict == DEV_ONLY else MIN_ROLE[verdict]


@lru_cache(maxsize=None)
def _path_min_role(template: str) -> Role | None:
    """Lowest role any method of the path needs on prod; None when no method of it is served (DEV_ONLY or unknown).

    Used for wrong methods only. GUEST counts as USER in every mode, so guest mode reveals no more here than `closed`."""
    roles = [MIN_ROLE[effective_verdict(verdict, mode="closed")] for (_method, path), verdict in ROUTE_POLICY.items()
             if path == template and verdict != DEV_ONLY]
    return min(roles) if roles else None


def clear_policy_cache() -> None:
    """For tests that add ROUTE_POLICY lines or change auth.anonymous_access after routes were built."""
    _route_verdict.cache_clear()
    _route_min_role.cache_clear()
    _path_min_role.cache_clear()


async def _gate(request: Request, min_role: Role, template: str, guest_route: bool = False) -> Response | None:
    """CSRF origin rule on every route; then, when `min_role` is above ANONYMOUS or on a GUEST route, resolve the caller
    (stored on the request) and return the refusal for a caller below `min_role`. None means: go on to the handler.
    An anonymous caller let through on a GUEST route is marked as a guest and charged one guest read.

    Raises HTTPException 403 (bad origin), 429 (guest read limit) or 503 (the caller cannot be established).
    """
    from Backend.app.auth.sessions import check_origin

    check_origin(request, request.method)
    if min_role == Role.ANONYMOUS and not guest_route:
        return None   # ANON: no lookup here; `current_caller` resolves on first use if the handler asks (R9)
    caller = await _resolve(request, template)
    if caller.role >= min_role:
        if guest_route and caller.role == Role.ANONYMOUS:
            abuse.current_guest.set(True)   # ClientContextMiddleware resets it for every request
            abuse.enforce("guest_read", request)
        return None
    if caller.role == Role.ANONYMOUS:
        return _not_authenticated()
    _log_denied(template)
    return await _not_found(request)


def _count_guest_request(searched: bool) -> None:
    """One served guest request for metrics: a read, and a search as well when it passed the guest search limit. A no-op
    when metrics are off (the metrics module is not even imported then)."""
    from Backend.app.observability import enabled

    if not enabled():
        return
    from Backend.app.observability.metrics import record_guest_request

    record_guest_request("read")
    if searched:
        record_guest_request("search")


def _renew_session_cookie(request: Request, response: Response) -> None:
    """Response hook of the sliding session: the resolver asked to re-set the cookie (same token, fresh Max-Age).

    Never overrides a session cookie the handler set or cleared itself (sign-in, sign-out).
    """
    renewal = getattr(request.state, "renew_cookie", None)
    if renewal is None:
        return
    from Backend.app.auth.sessions import has_session_cookie, set_session_cookie

    if not has_session_cookie(response):
        token, max_age_s = renewal
        set_session_cookie(response, token, max_age_s)


class StageRoute(APIRoute):
    """APIRoute that, on prod, enforces the route's verdict (minimum role or DEV_ONLY); no verdict is an import error.

    `mount_prefix` is the prefix main.py includes the router under; the route itself only knows its path inside
    the router.
    """

    mount_prefix = API_PREFIX

    async def handle(self, scope, receive, send) -> None:
        # The router calls handle() of the first route that matches the path but not the method (a "partial" match) and
        # Route.handle answers 405 + Allow, which would reveal that the path exists. On prod a path with no served method
        # answers 404 for every method, exactly like a missing one; on a served path a caller below the path's lowest
        # role gets the gate's answer (401 anonymous, 404 signed in), so a wrong method reveals no more than a right one.
        if is_prod() and scope["method"] not in (self.methods or ()):
            template = self.mount_prefix + self.path
            path_role = _path_min_role(template)
            if path_role is None:
                _log_denied(template)
                response = await _not_found(None)
                await response(scope, receive, send)
                return
            if path_role > Role.ANONYMOUS:
                refusal = await _gate(Request(scope, receive), path_role, template)
                if refusal is not None:
                    await refusal(scope, receive, send)
                    return
        await super().handle(scope, receive, send)

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        if not is_prod():
            return super().get_route_handler()
        template = self.mount_prefix + self.path
        methods = tuple(sorted(self.methods or ()))
        min_role = _route_min_role(template, methods)
        guest_route = _route_verdict(template, methods) == GUEST
        if min_role is None:
            async def denied(request: Request) -> Response:
                _log_denied(template)
                return await _not_found(request)

            return denied
        stock = super().get_route_handler()

        async def gated(request: Request) -> Response:
            # Inside the route handler, so the router has already chosen this route (no middleware).
            refusal = await _gate(request, min_role, template, guest_route)
            response = refusal if refusal is not None else await stock(request)
            # Counted only here, once the handler has answered: a request refused by the read or the search limit (or
            # one whose handler raised) never gets this far.
            if refusal is None and guest_route and abuse.current_guest.get():
                _count_guest_request(searched=request.scope.get(abuse.GUEST_SEARCH, False))
            # Renewal, wherever the lookup ran (the gate or `current_caller` inside the handler). Not applied when the
            # handler raises an HTTPException after a renewal (the exception handler builds that response), nor on the
            # wrong-method branch of `handle`: the database expiry then slid without the cookie being re-set. Harmless:
            # the browser cookie still has most of its 30 days, and the next renewal (24 hours on) re-sets it.
            _renew_session_cookie(request, response)
            return response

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
