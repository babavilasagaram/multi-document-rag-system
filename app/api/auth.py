"""Google Identity Services ID tokens. No user-supplied ownership fields."""
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.api.limits import consume
from app.capacity import query_slot, check_memory
from app.database.connection import get_connection
from pydantic import BaseModel, StrictBool

router = APIRouter(prefix="/auth", tags=["Authentication"])
keys = jwt.PyJWKClient("https://www.googleapis.com/oauth2/v3/certs", timeout=5)
bearer = HTTPBearer(auto_error=False)


@router.get("/config")
def config():
    if not settings.google_client_id:
        raise HTTPException(503, "Google sign-in is not configured.")
    return {"client_id": settings.google_client_id}


def authenticate(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    audience = config()["client_id"]
    unauthorized = HTTPException(401, "Sign in with Google.", headers={"WWW-Authenticate": "Bearer"})
    if not credentials or len(credentials.credentials) > 8192:
        raise unauthorized
    token = credentials.credentials
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
            raise unauthorized
        key = keys.get_signing_key(kid)
        claims = jwt.decode(
            token, key.key, algorithms=["RS256"], audience=audience,
            issuer=["https://accounts.google.com", "accounts.google.com"],
            options={"require": ["exp", "iat", "iss", "sub", "aud"], "strict_aud": True},
        )
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503, "Sign-in temporarily unavailable.") from None
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
        raise unauthorized from None
    sub = claims["sub"]
    if (not isinstance(sub, str) or not sub.strip() or len(sub) > 255 or "\x00" in sub
            or claims.get("azp", audience) != audience):
        raise unauthorized
    return {"sub": sub, "expires": claims["exp"],
            "email": claims.get("email") if claims.get("email_verified") is True else None}


@router.get("/me")
def me(identity: Annotated[dict, Depends(authenticate)]):
    return {**identity, "workspace_controls": True}


def current_owner(request: Request, identity: Annotated[dict, Depends(authenticate)]):
    operation = "read"
    if request.method == "POST" and request.scope["route"].path != "/documents/jobs/resume":
        operation = "query" if request.scope["route"].path in ("/query", "/query/stream") else "upload"
    owner = identity["sub"]
    if operation == "query":
        # Admit after identity verification but before the first database checkout.
        # Request-scoped yield holds the slot through streaming and disconnects.
        with query_slot(owner):
            consume(owner, operation)
            yield owner
    else:
        if operation == "upload":
            check_memory()
        consume(owner, operation)
        yield owner


Owner = Annotated[str, Depends(current_owner)]


class WorkspaceState(BaseModel):
    closed: StrictBool


@router.put("/workspace")
def set_workspace(state: WorkspaceState, identity: Annotated[dict, Depends(authenticate)]):
    owner = identity["sub"]
    consume(owner, "read", allow_closed=True)
    with get_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (owner,))
        if state.closed:
            db.execute("INSERT INTO closed_workspaces(owner_sub) VALUES (%s) ON CONFLICT DO NOTHING", (owner,))
        else:
            db.execute("DELETE FROM closed_workspaces WHERE owner_sub = %s", (owner,))
    return state
