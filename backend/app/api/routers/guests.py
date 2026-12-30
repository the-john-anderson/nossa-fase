"""Rotas do painel para gestão de convidados, lista de espera, rodadas, configurações e planilhas."""

from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.guest_schemas import (
    AdminGuestFamilyView,
    AdminGuestMemberView,
    AdminGuestsListView,
    AdminRoundsView,
)
from app.api.openapi import ADMIN, problems, requires
from app.api.routers.admin import new_admin_router
from app.api.services import Services
from app.domain.guests import (
    CreateGuestFamily,
    CreateGuestMember,
    CreateRsvpRound,
    EventSettings,
    ExportFormat,
    GuestFamilyId,
    GuestListStatus,
    GuestMemberId,
    GuestSummary,
    ImportCommitResult,
    ImportPreview,
    RsvpRound,
    RsvpRoundId,
    RsvpStatus,
    UpdateEventSettings,
    UpdateGuestFamily,
    UpdateGuestMember,
)
from app.domain.models import AdminRole

_XLSX_MEDIA: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_CSV_MEDIA: Final = "text/csv; charset=utf-8"

_settings_commands: TypeAdapter[UpdateEventSettings] = TypeAdapter(UpdateEventSettings)
_round_commands: TypeAdapter[CreateRsvpRound] = TypeAdapter(CreateRsvpRound)
_create_family_commands: TypeAdapter[CreateGuestFamily] = TypeAdapter(CreateGuestFamily)
_update_family_commands: TypeAdapter[UpdateGuestFamily] = TypeAdapter(UpdateGuestFamily)
_create_member_commands: TypeAdapter[CreateGuestMember] = TypeAdapter(CreateGuestMember)
_update_member_commands: TypeAdapter[UpdateGuestMember] = TypeAdapter(UpdateGuestMember)

ListStatusQuery = Annotated[GuestListStatus | None, Query()]
GroupQuery = Annotated[str | None, Query(max_length=80, pattern=r"^[^\x00-\x1f\x7f]*$")]
PriorityQuery = Annotated[int | None, Query(ge=1, le=4)]
SearchQuery = Annotated[str | None, Query(max_length=120, pattern=r"^[^\x00-\x1f\x7f]*$")]
RsvpStatusQuery = Annotated[RsvpStatus | None, Query()]
NeedsReconfirmQuery = Annotated[bool, Query()]
FilenameQuery = Annotated[str | None, Query(max_length=160)]
ExportFormatQuery = Annotated[ExportFormat, Query(alias="format")]


def build_admin_guests_router(services: Services) -> APIRouter:
    router = new_admin_router(services, roles=(AdminRole.COUPLE, AdminRole.PLANNER))
    _register_settings_and_rounds(router, services)
    _register_families(router, services)
    _register_members(router, services)
    _register_spreadsheets(router, services)
    return router


def _register_settings_and_rounds(router: APIRouter, services: Services) -> None:
    secured = requires(ADMIN)

    @router.get("/event-settings", openapi_extra=secured)
    async def get_event_settings() -> EventSettings:
        return await services.guests.get_settings()

    @router.patch(
        "/event-settings",
        openapi_extra=secured,
        responses=problems("payload-too-large", "validation"),
    )
    async def update_event_settings(request: Request) -> EventSettings:
        changes = await read_json(request, _settings_commands)
        return await services.guests.update_settings(changes)

    @router.get("/rsvp-rounds", openapi_extra=secured)
    async def list_rsvp_rounds() -> AdminRoundsView:
        return AdminRoundsView(rounds=await services.guests.list_rounds())

    @router.post(
        "/rsvp-rounds",
        status_code=201,
        openapi_extra=secured,
        responses=problems("payload-too-large", "validation"),
    )
    async def create_rsvp_round(request: Request) -> RsvpRound:
        command = await read_json(request, _round_commands)
        return await services.guests.create_round(command)

    @router.post(
        "/rsvp-rounds/{round_id}/activate",
        openapi_extra=secured,
        responses=problems("not-found", "validation"),
    )
    async def activate_rsvp_round(round_id: UUID) -> RsvpRound:
        return await services.guests.activate_round(RsvpRoundId(round_id))


def _register_families(router: APIRouter, services: Services) -> None:
    secured = requires(ADMIN)

    @router.get("/guests/summary", openapi_extra=secured)
    async def guests_summary() -> GuestSummary:
        return await services.guests.summary()

    @router.get("/guests/families", openapi_extra=secured, responses=problems("validation"))
    async def list_families(
        *,
        list_status: ListStatusQuery = None,
        group: GroupQuery = None,
        priority: PriorityQuery = None,
        q: SearchQuery = None,
        rsvp_status: RsvpStatusQuery = None,
        needs_reconfirmation: NeedsReconfirmQuery = False,
    ) -> AdminGuestsListView:
        families, active_round, settings = await services.guests.list_families(
            list_status=list_status,
            group_name=group,
            priority=priority,
            query=q,
            rsvp_status=rsvp_status,
            needs_reconfirmation=needs_reconfirmation,
        )
        return AdminGuestsListView(
            families=tuple(AdminGuestFamilyView.build(family) for family in families),
            active_round=active_round,
            settings=settings,
        )

    @router.post(
        "/guests/families",
        status_code=201,
        openapi_extra=secured,
        responses=problems("payload-too-large", "validation"),
    )
    async def create_family(request: Request) -> AdminGuestFamilyView:
        command = await read_json(request, _create_family_commands)
        return AdminGuestFamilyView.build(await services.guests.create_family(command))

    @router.patch(
        "/guests/families/{family_id}",
        openapi_extra=secured,
        responses=problems("not-found", "slots-exceeded", "payload-too-large", "validation"),
    )
    async def update_family(family_id: UUID, request: Request) -> AdminGuestFamilyView:
        changes = await read_json(request, _update_family_commands)
        return AdminGuestFamilyView.build(await services.guests.update_family(GuestFamilyId(family_id), changes))

    @router.post(
        "/guests/families/{family_id}/promote",
        openapi_extra=secured,
        responses=problems("not-found", "validation"),
    )
    async def promote_family(family_id: UUID) -> AdminGuestFamilyView:
        return AdminGuestFamilyView.build(await services.guests.promote_family(GuestFamilyId(family_id)))

    @router.delete(
        "/guests/families/{family_id}",
        status_code=204,
        openapi_extra=secured,
        responses=problems("not-found", "validation"),
    )
    async def delete_family(family_id: UUID) -> Response:
        await services.guests.delete_family(GuestFamilyId(family_id))
        return Response(status_code=204)


def _register_members(router: APIRouter, services: Services) -> None:
    secured = requires(ADMIN)

    @router.post(
        "/guests/families/{family_id}/members",
        status_code=201,
        openapi_extra=secured,
        responses=problems("not-found", "slots-exceeded", "head-already-exists", "payload-too-large", "validation"),
    )
    async def add_member(family_id: UUID, request: Request) -> AdminGuestMemberView:
        command = await read_json(request, _create_member_commands)
        return AdminGuestMemberView.build(await services.guests.add_member(GuestFamilyId(family_id), command))

    @router.patch(
        "/guests/members/{member_id}",
        openapi_extra=secured,
        responses=problems("not-found", "payload-too-large", "validation"),
    )
    async def update_member(member_id: UUID, request: Request) -> AdminGuestMemberView:
        changes = await read_json(request, _update_member_commands)
        return AdminGuestMemberView.build(await services.guests.update_member(GuestMemberId(member_id), changes))

    @router.delete(
        "/guests/members/{member_id}",
        status_code=204,
        openapi_extra=secured,
        responses=problems("not-found", "validation"),
    )
    async def delete_member(member_id: UUID) -> Response:
        await services.guests.delete_member(GuestMemberId(member_id))
        return Response(status_code=204)


def _register_spreadsheets(router: APIRouter, services: Services) -> None:
    secured = requires(ADMIN)

    @router.get(
        "/guests/template.xlsx",
        openapi_extra=secured,
        responses={200: {"content": {_XLSX_MEDIA: {}}, "description": "Planilha modelo de convidados (.xlsx)"}},
    )
    async def download_template() -> Response:
        return Response(
            content=services.guests.build_template(),
            media_type=_XLSX_MEDIA,
            headers={"Content-Disposition": 'attachment; filename="modelo-convidados-nossa-fase.xlsx"'},
        )

    @router.post(
        "/guests/import/preview",
        openapi_extra=secured,
        responses=problems("invalid-spreadsheet", "payload-too-large", "validation"),
    )
    async def preview_import(request: Request, filename: FilenameQuery = None) -> ImportPreview:
        payload = await request.body()
        return await services.guests.preview_import(payload, filename=filename)

    @router.post(
        "/guests/import/commit",
        openapi_extra=secured,
        responses=problems("invalid-spreadsheet", "payload-too-large", "validation"),
    )
    async def commit_import(request: Request, filename: FilenameQuery = None) -> ImportCommitResult:
        payload = await request.body()
        return await services.guests.commit_import(payload, filename=filename)

    @router.get(
        "/guests/export",
        openapi_extra=secured,
        responses={
            **problems("validation"),
            200: {
                "content": {_XLSX_MEDIA: {}, "text/csv": {}},
                "description": "Exportação da lista de convidados (.xlsx ou .csv)",
            },
        },
    )
    async def export_guests(
        fmt: ExportFormatQuery = ExportFormat.XLSX,
        list_status: ListStatusQuery = None,
        group: GroupQuery = None,
    ) -> Response:
        content = await services.guests.export_guests(fmt=fmt, list_status=list_status, group_name=group)
        if fmt is ExportFormat.CSV:
            return Response(
                content=content,
                media_type=_CSV_MEDIA,
                headers={"Content-Disposition": 'attachment; filename="convidados-nossa-fase.csv"'},
            )
        return Response(
            content=content,
            media_type=_XLSX_MEDIA,
            headers={"Content-Disposition": 'attachment; filename="convidados-nossa-fase.xlsx"'},
        )
