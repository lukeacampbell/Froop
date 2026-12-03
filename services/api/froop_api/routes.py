"""WEB-T01: every signed-in route in WEB-001, with its handler still to be built.

Each handler gets the caller's `sub` from `require_sub` and nothing else. Handlers
are thin: they call a store and return its result. Until its own task lands, a
route answers 501 `not_implemented`, which is not part of WEB-I01 and goes away
task by task. Built so far: `/me` (WEB-T05).

Not registered here: `POST /sources`, `DELETE /sources/{sourceId}`, and
`POST /sources/{sourceId}/refresh`. WEB-015 and JDM-I01 amendment A say the
fixed Jobicy feed has no private-board or refresh routes.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.routing import APIRoute

from .auth import require_sub
from .deps import get_profile_store
from .errors import ApiError
from .models import MeOut, SettingsBody, UploadBody
from .profile import ProfileStore
from .settings import validate_settings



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


@router.post("/uploads")
def post_uploads(body: UploadBody | None = None, sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T06")


@router.get("/experience")
def get_experience(sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T06")


@router.delete("/experience")
def delete_experience(sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T06")


@router.get("/sources")
def get_sources(sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T07")


@router.post("/subscriptions/{sourceId}")
def post_subscription(sourceId: str, sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T07")


@router.delete("/subscriptions/{sourceId}")
def delete_subscription(sourceId: str, sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T07")


@router.get("/matches")
def get_matches(sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T08")


@router.get("/matches/{postingKey}")
def get_match(postingKey: str, sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T08")


@router.put("/matches/{postingKey}/applied")
def put_applied(postingKey: str, sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T09")


@router.delete("/matches/{postingKey}/applied")
def delete_applied(postingKey: str, sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T09")


@router.post("/matches/{postingKey}/regenerate")
def post_regenerate(postingKey: str, sub: str = Depends(require_sub)):
    return not_built(sub, "WEB-T10")
