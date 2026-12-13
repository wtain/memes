"""People management routes (auth A2): who may sign in, with which role. Every route is ADMIN.

- `GET /api/people/users` -> `{users: [...]}`; `GET /api/people/invites` -> `{invites: [...]}`.
- `POST /api/people/invites {email, role}` -> 201 the invite; `POST /api/people/invites/{id}/revoke` -> 204.
- `POST /api/people/users/{id}/role {role}`, `.../disable`, `.../enable` -> the user; `.../revoke-sessions` -> `{revoked: n}`.
Writes are POST only (the edge refuses PUT, PATCH and DELETE under /api/*) and live outside /api/admin* (dev-only).
A refusal is `{"detail": <code>}`: 409 self, last_admin, invite_exists, user_exists; 404 not_found; 422 bad_role, bad_email.
On dev the two GET routes read the pulled `users` rows and every POST answers 409 `people_are_managed_on_prod` (people
are managed on prod; a dev edit would be overwritten by the next pull).
Privacy (docs/observability.md): an email appears in these answers only; no email, name or id reaches a log line or a
metric label, and no answer carries a token hash or a session id. Design:
docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import uuid
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.roles import Caller
from Backend.app.repositories.auth_repository import AuthRepository
from Backend.app.services.people_service import InviteRow, PeopleError, PeopleService
from Backend.app.stage_policy import current_caller, make_router
from Backend.app.types.generated.change_role_request import Schema as ChangeRoleRequest
from Backend.app.types.generated.create_invite_request import Schema as CreateInviteRequest
from Backend.app.types.generated.people_invite import Schema as PeopleInvite
from Backend.app.types.generated.people_invites_response import Schema as PeopleInvitesResponse
from Backend.app.types.generated.people_revoked_response import Schema as PeopleRevokedResponse
from Backend.app.types.generated.people_user import Schema as PeopleUser
from Backend.app.types.generated.people_users_response import Schema as PeopleUsersResponse
from config.stage import is_prod
from Storage.db import get_async_db

router = make_router(prefix="/people", tags=["people"])

STATUS_BY_CODE = {"self": 409, "last_admin": 409, "invite_exists": 409, "user_exists": 409, "not_found": 404,
                  "bad_role": 422, "bad_email": 422}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _service(db: AsyncSession) -> PeopleService:
    return PeopleService(AuthRepository(db))


def _writable() -> None:
    """Dev refuses every write: people live on prod. A route dependency, so it answers before the path and body are validated."""
    if not is_prod():
        raise HTTPException(status_code=409, detail="people_are_managed_on_prod")


def _refuse(error: PeopleError) -> HTTPException:
    return HTTPException(status_code=STATUS_BY_CODE.get(error.code, 409), detail=error.code)


def _user(row, caller: Caller) -> PeopleUser:
    return PeopleUser(id=row.id, displayName=row.display_name, email=row.email, role=row.role, status=row.status,
                      lastLoginAt=row.last_login_at, isSelf=row.id == caller.user_id)


def _invite(row: InviteRow) -> PeopleInvite:
    return PeopleInvite(id=row.id, email=row.email, role=row.role, state=row.state, createdAt=row.created_at,
                        expiresAt=row.expires_at)


@router.get("/users", response_model=PeopleUsersResponse)
async def list_users(db: AsyncSession = Depends(get_async_db), caller: Caller = Depends(current_caller)):
    users = await _service(db).list_users()
    return PeopleUsersResponse(users=[_user(u, caller) for u in users])


@router.get("/invites", response_model=PeopleInvitesResponse)
async def list_invites(db: AsyncSession = Depends(get_async_db)):
    rows = await _service(db).list_invites(_now())
    return PeopleInvitesResponse(invites=[_invite(r) for r in rows])


@router.post("/invites", dependencies=[Depends(_writable)], status_code=201, response_model=PeopleInvite)
async def create_invite(body: CreateInviteRequest, db: AsyncSession = Depends(get_async_db),
                        caller: Caller = Depends(current_caller)):
    try:
        row = await _service(db).create_invite(caller, _now(), body.email, body.role.value)
    except PeopleError as error:
        raise _refuse(error) from None
    return _invite(row)


@router.post("/invites/{invite_id}/revoke", dependencies=[Depends(_writable)], status_code=204)
async def revoke_invite(invite_id: uuid.UUID, db: AsyncSession = Depends(get_async_db),
                        caller: Caller = Depends(current_caller)):
    try:
        await _service(db).revoke_invite(caller, _now(), invite_id)
    except PeopleError as error:
        raise _refuse(error) from None
    return Response(status_code=204)


@router.post("/users/{user_id}/role", dependencies=[Depends(_writable)], response_model=PeopleUser)
async def change_role(user_id: uuid.UUID, body: ChangeRoleRequest, db: AsyncSession = Depends(get_async_db),
                      caller: Caller = Depends(current_caller)):
    try:
        user = await _service(db).change_role(caller, _now(), user_id, body.role.value)
    except PeopleError as error:
        raise _refuse(error) from None
    return _user(user, caller)


@router.post("/users/{user_id}/disable", dependencies=[Depends(_writable)], response_model=PeopleUser)
async def disable_user(user_id: uuid.UUID, db: AsyncSession = Depends(get_async_db),
                       caller: Caller = Depends(current_caller)):
    try:
        user = await _service(db).disable(caller, _now(), user_id)
    except PeopleError as error:
        raise _refuse(error) from None
    return _user(user, caller)


@router.post("/users/{user_id}/enable", dependencies=[Depends(_writable)], response_model=PeopleUser)
async def enable_user(user_id: uuid.UUID, db: AsyncSession = Depends(get_async_db),
                      caller: Caller = Depends(current_caller)):
    try:
        user = await _service(db).enable(caller, _now(), user_id)
    except PeopleError as error:
        raise _refuse(error) from None
    return _user(user, caller)


@router.post("/users/{user_id}/revoke-sessions", dependencies=[Depends(_writable)], response_model=PeopleRevokedResponse)
async def revoke_sessions(user_id: uuid.UUID, db: AsyncSession = Depends(get_async_db),
                          caller: Caller = Depends(current_caller)):
    try:
        count = await _service(db).revoke_sessions(caller, _now(), user_id)
    except PeopleError as error:
        raise _refuse(error) from None
    return PeopleRevokedResponse(revoked=count)
