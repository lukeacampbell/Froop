"""WEB-T01: every signed-in route in WEB-001, with its handler still to be built.

Each handler gets the caller's `sub` from `require_sub` and nothing else. Handlers
are thin: they call a store and return its result. Until its own task lands, a
route answers 501 `not_implemented`, which is not part of WEB-I01 and goes away
task by task. A route is built once its handler calls a store instead of `not_built`.

Not registered here: `POST /sources`, `DELETE /sources/{sourceId}`, and
`POST /sources/{sourceId}/refresh`. WEB-015 and JDM-I01 amendment A say the
fixed Jobicy feed has no private-board or refresh routes.
"""
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from .applied import AppliedStore
from .deps import get_applied_store
from .models import AppliedOut
from .auth import require_sub
from .deps import get_bank, get_profile_store, get_regeneration_store
from .errors import ApiError
from .deps import get_match_store
from .matches import DEFAULT_LIMIT, MAX_LIMIT, MatchStore
from .models import MatchesOut, MatchOut
from .models import ExperienceOut, MeOut, RegenerateOut, SettingsBody, UploadBody, UploadOut
from .profile import ProfileStore
from .regeneration import RegenerationStore, parse_idempotency_key
from .settings import validate_settings
from .deps import get_source_store
from .models import SourcesOut
from .sources import SourceStore



class SignedInRoute(APIRoute):
    """Checks sign-in before FastAPI reads the body.

    FastAPI parses a JSON body before it runs dependencies, so without this a
    request with no claims and a malformed body would get 400 instead of 401.
    """

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def signed_in_first(request: Request):
            require_sub(request)
            return await handle(request)

        return signed_in_first


router = APIRouter(route_class=SignedInRoute)


def not_built(sub: str, task: str):
    """Placeholder for a handler. `sub` is the only identity a handler receives."""
    raise ApiError(501, "not_implemented", f"This endpoint is not built yet ({task}).")


@router.get("/me", response_model=MeOut)
def get_me(sub: str = Depends(require_sub), store: ProfileStore = Depends(get_profile_store)):
    return store.get_or_create(sub)


@router.put("/me", response_model=MeOut)
def put_me(body: SettingsBody, sub: str = Depends(require_sub), store: ProfileStore = Depends(get_profile_store)):
    return store.replace_settings(sub, validate_settings(body.model_dump()))


@router.post("/uploads", response_model=UploadOut)
def post_uploads(body: UploadBody | None = None, sub: str = Depends(require_sub), bank=Depends(get_bank),
                 regen: RegenerationStore = Depends(get_regeneration_store)):
    regenerate = body is not None and body.regenerate
    upload = bank.create_upload(sub, regenerate=regenerate)
    if regenerate:
        # WEB-013: the command is saved before the link is returned. If it can't be, this
        # raises, the student gets a 500 and no link, and the unused upload record expires.
        regen.request_upload(sub, upload["docId"])
    return {"docId": upload["docId"], "upload": {"url": upload["url"], "fields": upload["fields"]},
            "expiresAt": upload["expiresAt"]}


@router.get("/experience", response_model=ExperienceOut)
def get_experience(sub: str = Depends(require_sub), bank=Depends(get_bank)):
    latest = bank.upload_status(sub)
    current = bank.get_bank(sub)
    body = {"status": latest["status"]}
    if latest.get("docId") is not None:
        body["docId"] = latest["docId"]
    # The package gives a reason for a failed upload, and may give one for a partial one
    # (`parsed_with_unclassified`, EB-027). Whatever it gives is passed on unchanged.
    if latest.get("reason") is not None:
        body["reason"] = latest["reason"]
    if current["docId"] is not None:
        body["bank"] = current
    # Returned as is, so the bank reaches the dashboard exactly as the package built it.
    return JSONResponse(body)


@router.delete("/experience", status_code=204)
def delete_experience(sub: str = Depends(require_sub), bank=Depends(get_bank)):
    bank.delete_bank(sub)
    return Response(status_code=204)


@router.get("/sources", response_model=SourcesOut)
def get_sources(sub: str = Depends(require_sub), store: SourceStore = Depends(get_source_store)):
    return store.list_sources(sub)


@router.post("/subscriptions/{sourceId}", status_code=201)
def post_subscription(sourceId: str, sub: str = Depends(require_sub), store: SourceStore = Depends(get_source_store)):
    store.subscribe(sub, sourceId)
    return Response(status_code=201)


@router.delete("/subscriptions/{sourceId}", status_code=204)
def delete_subscription(sourceId: str, sub: str = Depends(require_sub), store: SourceStore = Depends(get_source_store)):
    store.unsubscribe(sub, sourceId)
    return Response(status_code=204)


@router.get("/matches", response_model=MatchesOut, response_model_exclude_unset=True)
def get_matches(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
    sub: str = Depends(require_sub),
    store: MatchStore = Depends(get_match_store),
):
    return store.list_matches(sub, limit, cursor)


@router.get("/matches/{postingKey}", response_model=MatchOut)
def get_match(postingKey: str, sub: str = Depends(require_sub), store: MatchStore = Depends(get_match_store)):
    return store.get_match(sub, postingKey)


@router.put("/matches/{postingKey}/applied", response_model=AppliedOut)
def put_applied(postingKey: str, sub: str = Depends(require_sub), store: AppliedStore = Depends(get_applied_store)):
    return {"appliedAt": store.mark_applied(sub, postingKey)}


@router.delete("/matches/{postingKey}/applied", status_code=204)
def delete_applied(postingKey: str, sub: str = Depends(require_sub), store: AppliedStore = Depends(get_applied_store)):
    store.clear_applied(sub, postingKey)
    return Response(status_code=204)


@router.post("/matches/{postingKey}/regenerate", status_code=202, response_model=RegenerateOut)
def post_regenerate(postingKey: str, sub: str = Depends(require_sub),
                    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
                    regen: RegenerationStore = Depends(get_regeneration_store)):
    request_id = parse_idempotency_key(idempotency_key)
    return JSONResponse({"requestId": regen.request_match(sub, postingKey, request_id)}, status_code=202)
