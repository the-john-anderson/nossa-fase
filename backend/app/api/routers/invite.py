"""Rotas da tela /convite: validação do código, sessão do convidado, RSVP e QR Code."""

from typing import Annotated, Final

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.guest_schemas import InviteSessionView
from app.api.openapi import GUEST_SESSION, problems, requires
from app.api.services import Services
from app.application.invite import GUEST_SESSION_EXPIRES
from app.domain.guests import InviteEnter, SubmitRsvp

GUEST_SESSION_COOKIE: Final = "nossafase_guest_session"
_GUEST_COOKIE_PATH: Final = "/api/invite"

_enter_commands: TypeAdapter[InviteEnter] = TypeAdapter(InviteEnter)
_rsvp_commands: TypeAdapter[SubmitRsvp] = TypeAdapter(SubmitRsvp)

GuestCookie = Annotated[str | None, Cookie(alias=GUEST_SESSION_COOKIE, include_in_schema=False)]


def build_invite_router(services: Services) -> APIRouter:
    router = APIRouter(prefix="/invite", responses=problems("rate-limited"))
    secured = requires(GUEST_SESSION)

    @router.post("/enter", responses=problems("not-found", "payload-too-large", "validation"))
    async def enter(request: Request, response: Response) -> InviteSessionView:
        command = await read_json(request, _enter_commands)
        token, session = await services.invite.enter(command.invite_code)
        response.set_cookie(
            key=GUEST_SESSION_COOKIE,
            value=token,
            expires=GUEST_SESSION_EXPIRES,
            httponly=True,
            secure=services.options.cookie_secure,
            samesite="lax",
            path=_GUEST_COOKIE_PATH,
        )
        return InviteSessionView.build(session)

    @router.post("/logout", status_code=204)
    async def logout() -> Response:
        response = Response(status_code=204)
        response.delete_cookie(
            key=GUEST_SESSION_COOKIE,
            path=_GUEST_COOKIE_PATH,
            httponly=True,
            secure=services.options.cookie_secure,
            samesite="lax",
        )
        return response

    @router.get("/session", openapi_extra=secured, responses=problems("unauthorized"))
    async def get_session(guest_cookie: GuestCookie = None) -> InviteSessionView:
        return InviteSessionView.build(await services.invite.get_session(guest_cookie))

    @router.put(
        "/rsvp",
        openapi_extra=secured,
        responses=problems("unauthorized", "rsvp-locked", "slots-exceeded", "payload-too-large", "validation"),
    )
    async def submit_rsvp(request: Request, guest_cookie: GuestCookie = None) -> InviteSessionView:
        _ = await services.invite.authenticate(guest_cookie)
        command = await read_json(request, _rsvp_commands)
        return InviteSessionView.build(await services.invite.submit_rsvp(guest_cookie, command))

    @router.get(
        "/qr.png",
        openapi_extra=secured,
        responses={
            **problems("unauthorized"),
            200: {"content": {"image/png": {}}, "description": "QR Code da família em PNG"},
        },
    )
    async def qr_png(guest_cookie: GuestCookie = None) -> Response:
        data = await services.invite.qr_png(guest_cookie)
        return Response(
            content=data,
            media_type="image/png",
            headers={"Content-Disposition": 'inline; filename="convite-nossa-fase.png"'},
        )

    @router.get(
        "/qr.svg",
        openapi_extra=secured,
        responses={
            **problems("unauthorized"),
            200: {"content": {"image/svg+xml": {}}, "description": "QR Code da família em SVG"},
        },
    )
    async def qr_svg(guest_cookie: GuestCookie = None) -> Response:
        data = await services.invite.qr_svg(guest_cookie)
        return Response(content=data, media_type="image/svg+xml")

    return router
