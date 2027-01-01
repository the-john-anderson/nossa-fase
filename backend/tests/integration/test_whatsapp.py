"""Testes de integração da Fase 4: WhatsApp Meta Cloud API, campanhas, alerta automático ao chefe e webhook."""

import asyncio
import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast, override
from uuid import UUID, uuid7

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.api.guest_schemas import AdminGuestFamilyView, AdminGuestsListView, InviteSessionView
from app.api.whatsapp_schemas import AdminWhatsAppMessagesView, parse_whatsapp_cursor
from app.application.invite import InviteService
from app.application.whatsapp import WhatsAppService
from app.domain.errors import InvalidInputError, StorageError, WhatsAppDeliveryError
from app.domain.guests import (
    AgeBracket,
    CompanionInput,
    CreateGuestFamily,
    CreateGuestMember,
    GuestFamily,
    GuestFamilyId,
    GuestListStatus,
    MemberRsvpInput,
    RsvpDeclineNotice,
    RsvpRound,
    RsvpStatus,
    SubmitRsvp,
    UpdateGuestMember,
)
from app.domain.whatsapp import (
    DispatchWhatsAppCampaign,
    DispatchWhatsAppResult,
    WhatsAppCampaignTemplate,
    WhatsAppMessageId,
    WhatsAppMessageStatus,
    WhatsAppRecipientFilter,
    WhatsAppSendRequest,
    WhatsAppSendResult,
    WhatsAppTemplate,
)
from app.infra.config import Settings
from app.infra.db.guests import PostgresGuestRepository
from app.infra.db.whatsapp import PostgresWhatsAppRepository
from app.infra.event_info import load_event_info
from app.infra.qrcode import SegnoQrCodeRenderer
from app.infra.whatsapp.meta import MetaWhatsAppGateway
from app.infra.whatsapp.webhook import parse_meta_webhook, verify_meta_signature
from tests.conftest import ADMIN_COOKIE, PLANNER_COOKIE, WHATSAPP_APP_SECRET, WHATSAPP_VERIFY_TOKEN
from tests.fake_http import body_of

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from app.infra.db.database import Database
    from tests.conftest import World

pytestmark = pytest.mark.anyio


def _sign_meta(body: bytes, secret: str = WHATSAPP_APP_SECRET) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class _RecordingGateway:
    def __init__(self, *, fail_phones: set[str] | None = None) -> None:
        self.requests: list[WhatsAppSendRequest] = []
        self._fail_phones: set[str] = fail_phones or set()

    async def send_template(self, request: WhatsAppSendRequest) -> WhatsAppSendResult:
        self.requests.append(request)
        if request.phone in self._fail_phones:
            reason = "http_429_meta_131048"
            raise WhatsAppDeliveryError(reason)
        return WhatsAppSendResult(meta_message_id=f"wamid.rec.{request.message_id.hex}")


@asynccontextmanager
async def _alerts_running(service: WhatsAppService) -> AsyncGenerator[None]:
    """Roda a rotina de alertas, como o lifespan do site, e na saída espera os que já foram agendados."""
    task = asyncio.create_task(service.run_decline_alerts())
    try:
        yield
        await service.finish_decline_alerts()
    finally:
        _ = task.cancel()
        _ = await asyncio.wait([task])


async def test_manual_campaign_dispatch_and_history_pagination(client: httpx.AsyncClient) -> None:
    created = await client.post(
        "/api/admin/guests/families",
        headers=PLANNER_COOKIE,
        json={
            "label": "Família Costa",
            "list_status": "invited",
            "priority": 1,
            "group_name": "Amigos",
            "max_slots": 4,
            "members": [
                {"full_name": "Carlos Costa", "phone": "21988881111", "age_bracket": "adult", "is_head": True},
                {"full_name": "Daniela Costa", "phone": "21988882222", "age_bracket": "adult", "is_head": False},
                {"full_name": "Enzo Costa", "phone": None, "age_bracket": "child", "is_head": False},
            ],
        },
    )
    assert created.status_code == 201, created.text
    family = AdminGuestFamilyView.model_validate_json(created.content)
    daniela_id = family.members[1].id

    # Marca Daniela como recusada para provar exclusão automática do disparo.
    declined = await client.patch(
        f"/api/admin/guests/members/{daniela_id}",
        headers=PLANNER_COOKIE,
        json={
            "full_name": "Daniela Costa",
            "phone": "21988882222",
            "age_bracket": "adult",
            "is_head": False,
            "rsvp_status": "declined",
            "dietary_restrictions": None,
            "whatsapp_opt_out": False,
        },
    )
    assert declined.status_code == 200

    # Família em lista de espera não entra no disparo.
    waitlist = await client.post(
        "/api/admin/guests/families",
        headers=PLANNER_COOKIE,
        json={
            "label": "Família Espera",
            "list_status": "waitlist",
            "priority": 3,
            "group_name": "Trabalho",
            "max_slots": 1,
            "members": [
                {"full_name": "Pedro Espera", "phone": "21977770000", "age_bracket": "adult", "is_head": True},
            ],
        },
    )
    assert waitlist.status_code == 201

    dispatched = await client.post(
        "/api/admin/whatsapp/dispatch",
        headers=PLANNER_COOKIE,
        json={"template_name": "convite_inicial", "recipient_filter": "all_invited"},
    )
    assert dispatched.status_code == 200, dispatched.text
    summary = DispatchWhatsAppResult.model_validate_json(dispatched.content)
    assert summary.template_name is WhatsAppTemplate.CONVITE_INICIAL
    assert summary.trigger_type == "manual_campaign"
    assert summary.targeted == 1
    assert summary.sent == 1
    assert summary.failed == 0
    assert summary.skipped_declined == 1
    assert summary.skipped_opt_out == 0
    assert summary.skipped_no_phone == 1

    # Segundo disparo (lembrete_rodada) para testar paginação com cursor.
    second = await client.post(
        "/api/admin/whatsapp/dispatch",
        headers=ADMIN_COOKIE,
        json={"template_name": "lembrete_rodada", "recipient_filter": "pending_in_round"},
    )
    assert second.status_code == 200
    assert DispatchWhatsAppResult.model_validate_json(second.content).sent == 1

    page1 = await client.get("/api/admin/whatsapp/messages", headers=PLANNER_COOKIE, params={"limit": 1})
    assert page1.status_code == 200
    data1 = AdminWhatsAppMessagesView.model_validate_json(page1.content)
    assert data1.provider == "mock"
    assert len(data1.messages) == 1
    assert data1.next_before is not None

    page2 = await client.get(
        "/api/admin/whatsapp/messages",
        headers=PLANNER_COOKIE,
        params={"limit": 1, "before": data1.next_before, "family_id": str(family.id), "status": "sent"},
    )
    assert page2.status_code == 200
    data2 = AdminWhatsAppMessagesView.model_validate_json(page2.content)
    assert len(data2.messages) == 1
    assert data2.messages[0].id != data1.messages[0].id
    assert data2.messages[0].family_label == "Família Costa"
    assert data2.messages[0].member_name == "Carlos Costa"


async def test_eve_qr_code_campaign_includes_qr_png_header_and_handles_failures(database: Database) -> None:
    guests = PostgresGuestRepository(database)
    repo = PostgresWhatsAppRepository(database)
    gateway = _RecordingGateway(fail_phones={"21966660002"})
    service = WhatsAppService(
        guests=guests,
        messages=repo,
        gateway=gateway,
        qr=SegnoQrCodeRenderer(),
        provider="meta",
        site_url="https://nossafase.live/",
    )

    family = await guests.create_family(
        GuestFamilyId(uuid7()),
        CreateGuestFamily(
            label="Família Neves",
            list_status=GuestListStatus.INVITED,
            max_slots=3,
            members=(
                CreateGuestMember(
                    full_name="Ana Neves", phone="21966660001", age_bracket=AgeBracket.ADULT, is_head=True
                ),
                CreateGuestMember(
                    full_name="Bruno Neves", phone="21966660002", age_bracket=AgeBracket.ADULT, is_head=False
                ),
            ),
        ),
        invite_code="NEVES234",
        qr_token="qr_token_neves_seguro_1234567890abcdef",
        at=(await guests.get_settings()).updated_at,
    )
    for member in family.members:
        _ = await guests.update_member(
            member.id,
            UpdateGuestMember(
                full_name=member.full_name,
                phone=member.phone,
                age_bracket=member.age_bracket,
                is_head=member.is_head,
                rsvp_status=RsvpStatus.CONFIRMED,
            ),
            at=family.created_at,
        )

    result = await service.dispatch_campaign(
        DispatchWhatsAppCampaign(
            template_name=WhatsAppCampaignTemplate.VESPERA_QRCODE,
            recipient_filter=WhatsAppRecipientFilter.CONFIRMED,
            include_qr_image_header=True,
        )
    )
    assert result.trigger_type == "eve_qr_code"
    assert result.targeted == 2
    assert result.sent == 1
    assert result.failed == 1
    assert len(gateway.requests) == 2
    for req in gateway.requests:
        assert req.header_image_png is not None
        assert req.header_image_png.startswith(b"\x89PNG\r\n\x1a\n")
        assert req.invite_url.startswith("https://nossafase.live/convite?c=NEVES234&m=")

    page = await service.list_messages(before=None, limit=10)
    statuses = {msg.phone: (msg.status, msg.error_detail) for msg in page.messages}
    assert statuses["21966660001"] == (WhatsAppMessageStatus.SENT, None)
    assert statuses["21966660002"] == (WhatsAppMessageStatus.FAILED, "http_429_meta_131048")


async def _campaign_family(guests: PostgresGuestRepository, *phones: str) -> GuestFamily:
    return await guests.create_family(
        GuestFamilyId(uuid7()),
        CreateGuestFamily(
            label="Família Campanha",
            max_slots=len(phones),
            members=tuple(
                CreateGuestMember(
                    full_name=f"Convidado {index}", phone=phone, age_bracket=AgeBracket.ADULT, is_head=index == 0
                )
                for index, phone in enumerate(phones)
            ),
        ),
        invite_code="CAMP2345",
        qr_token="qr_token_campanha_segura_1234567890abc",
        at=datetime.now(UTC),
    )


async def test_guest_removed_mid_campaign_does_not_stop_the_others(database: Database) -> None:
    guests = PostgresGuestRepository(database)
    family = await _campaign_family(guests, "21966661001", "21966661002", "21966661003")
    removed = family.members[1].id

    class _RemovingGateway(_RecordingGateway):
        @override
        async def send_template(self, request: WhatsAppSendRequest) -> WhatsAppSendResult:
            if not self.requests:
                async with database.transaction() as connection:
                    _ = await connection.execute("DELETE FROM guest_members WHERE id = %(id)s", {"id": removed})
            return await super().send_template(request)

    gateway = _RemovingGateway()
    service = WhatsAppService(
        guests=guests,
        messages=PostgresWhatsAppRepository(database),
        gateway=gateway,
        qr=SegnoQrCodeRenderer(),
        provider="meta",
    )
    result = await service.dispatch_campaign(
        DispatchWhatsAppCampaign(template_name=WhatsAppCampaignTemplate.CONVITE_INICIAL)
    )
    assert (result.targeted, result.sent, result.failed) == (3, 2, 1)
    assert [request.phone for request in gateway.requests] == ["21966661001", "21966661003"]
    page = await service.list_messages(before=None, limit=10)
    assert {(m.phone, m.status) for m in page.messages} == {
        ("21966661001", WhatsAppMessageStatus.SENT),
        ("21966661003", WhatsAppMessageStatus.SENT),
    }


@pytest.mark.parametrize("status", ["delivered", "failed"])
async def test_status_that_arrives_before_the_send_result_is_kept(database: Database, status: str) -> None:
    guests = PostgresGuestRepository(database)
    _ = await _campaign_family(guests, "21966662001")

    class _HastyGateway(_RecordingGateway):
        """A Meta avisa a entrega antes de a resposta do envio chegar aqui."""

        @override
        async def send_template(self, request: WhatsAppSendRequest) -> WhatsAppSendResult:
            result = await super().send_template(request)
            notice = {
                "id": result.meta_message_id,
                "status": status,
                "biz_opaque_callback_data": str(request.message_id),
            }
            body = json.dumps({"entry": [{"changes": [{"value": {"statuses": [notice]}}]}]}).encode()
            await service.handle_webhook(parse_meta_webhook(body))
            return result

    service = WhatsAppService(
        guests=guests,
        messages=PostgresWhatsAppRepository(database),
        gateway=_HastyGateway(),
        qr=SegnoQrCodeRenderer(),
        provider="meta",
    )
    result = await service.dispatch_campaign(
        DispatchWhatsAppCampaign(template_name=WhatsAppCampaignTemplate.CONVITE_INICIAL)
    )
    assert result.sent == 1
    (message,) = (await service.list_messages(before=None, limit=10)).messages
    assert message.status == status
    assert message.error_detail == ("delivery_failed" if status == "failed" else None)
    assert message.meta_message_id is not None


async def test_lost_send_result_keeps_the_campaign_going(database: Database) -> None:
    guests = PostgresGuestRepository(database)
    _ = await _campaign_family(guests, "21966663001", "21966663002")

    class _ForgetfulRepository(PostgresWhatsAppRepository):
        @override
        async def record_send_result(
            self,
            message_id: WhatsAppMessageId,
            *,
            status: WhatsAppMessageStatus,
            meta_message_id: str | None,
            error_detail: str | None,
            at: datetime,
        ) -> None:
            raise StorageError

    service = WhatsAppService(
        guests=guests,
        messages=_ForgetfulRepository(database),
        gateway=_RecordingGateway(),
        qr=SegnoQrCodeRenderer(),
        provider="meta",
    )
    result = await service.dispatch_campaign(
        DispatchWhatsAppCampaign(template_name=WhatsAppCampaignTemplate.CONVITE_INICIAL)
    )
    assert (result.sent, result.failed) == (2, 0)
    page = await service.list_messages(before=None, limit=10)
    assert [message.status for message in page.messages] == [WhatsAppMessageStatus.QUEUED] * 2
    first = page.messages[0]
    notice = {"id": "wamid.tardio", "status": "read", "biz_opaque_callback_data": str(first.id)}
    ignored = {"id": "wamid.alheio", "status": "read", "biz_opaque_callback_data": "de-outro-sistema"}
    body = json.dumps({"entry": [{"changes": [{"value": {"statuses": [notice, ignored]}}]}]}).encode()
    await service.handle_webhook(parse_meta_webhook(body))
    after = await service.list_messages(before=None, limit=10)
    assert {m.id: m.status for m in after.messages}[first.id] is WhatsAppMessageStatus.READ


async def test_auto_companion_decline_alert_respects_all_four_conditions(
    client: httpx.AsyncClient, world: World
) -> None:
    created = await client.post(
        "/api/admin/guests/families",
        headers=ADMIN_COOKIE,
        json={
            "label": "Família Alerta",
            "list_status": "invited",
            "priority": 1,
            "group_name": "Família",
            "max_slots": 5,
            "members": [
                {"full_name": "Chefe João", "phone": "21955550001", "age_bracket": "adult", "is_head": True},
                {"full_name": "Admin Adulto", "phone": "21955550002", "age_bracket": "adult", "is_head": False},
            ],
        },
    )
    assert created.status_code == 201
    family = AdminGuestFamilyView.model_validate_json(created.content)
    head_id = str(family.members[0].id)
    admin_adult_id = str(family.members[1].id)

    entered = await client.post("/api/invite/enter", json={"invite_code": family.invite_code})
    assert entered.status_code == 200

    # Chefe cadastra acompanhantes adultos e uma criança.
    added = await client.put(
        "/api/invite/rsvp",
        json={
            "actor_member_id": head_id,
            "responses": [{"member_id": head_id, "rsvp_status": "confirmed"}],
            "new_companions": [
                {"full_name": "Acompanhante Adulto 1", "age_bracket": "adult", "phone": "21955550003"},
                {"full_name": "Acompanhante Adulto 2", "age_bracket": "adult", "phone": "21955550004"},
                {"full_name": "Criança Acompanhante", "age_bracket": "child", "phone": None},
            ],
        },
    )
    assert added.status_code == 200, added.text
    session = InviteSessionView.model_validate_json(added.content)
    members = {m.full_name: m for m in session.family.members}
    comp1_id = str(members["Acompanhante Adulto 1"].id)
    comp2_id = str(members["Acompanhante Adulto 2"].id)
    child_id = str(members["Criança Acompanhante"].id)

    # Caso 1: Próprio chefe recusa Acompanhante Adulto 2 -> NÃO dispara alerta!
    self_decline = await client.put(
        "/api/invite/rsvp",
        json={
            "actor_member_id": head_id,
            "responses": [{"member_id": comp2_id, "rsvp_status": "declined"}],
        },
    )
    assert self_decline.status_code == 200

    # Caso 2: Acompanhante cadastrado pelo ADMIN recusa a si mesmo -> NÃO dispara alerta!
    admin_decline = await client.put(
        "/api/invite/rsvp",
        json={
            "actor_member_id": admin_adult_id,
            "responses": [{"member_id": admin_adult_id, "rsvp_status": "declined"}],
        },
    )
    assert admin_decline.status_code == 200

    # Caso 3: Acompanhante adulto recusa a criança -> NÃO dispara alerta (criança não é adulto)!
    child_decline = await client.put(
        "/api/invite/rsvp",
        json={
            "actor_member_id": comp1_id,
            "responses": [{"member_id": child_id, "rsvp_status": "declined"}],
        },
    )
    assert child_decline.status_code == 200

    async with _alerts_running(world.whatsapp):
        pass
    before_msgs = await world.whatsapp.list_messages(before=None, limit=20)
    assert before_msgs.messages == ()

    # Caso 4: Acompanhante Adulto 1 (head_of_family, adult, is_head=False) recusa com actor != head -> DISPARA!
    comp_decline = await client.put(
        "/api/invite/rsvp",
        json={
            "actor_member_id": comp1_id,
            "responses": [{"member_id": comp1_id, "rsvp_status": "declined"}],
        },
    )
    assert comp_decline.status_code == 200

    async with _alerts_running(world.whatsapp):
        pass
    after_msgs = await world.whatsapp.list_messages(before=None, limit=20)
    assert len(after_msgs.messages) == 1
    alert = after_msgs.messages[0]
    assert alert.template_name is WhatsAppTemplate.ALERTA_ACOMPANHANTE_RECUSADO
    assert alert.trigger_type == "auto_companion_declined"
    assert str(alert.member_id) == head_id
    assert alert.phone == "21955550001"
    assert alert.status is WhatsAppMessageStatus.SENT


async def test_auto_alert_failure_never_breaks_rsvp_submission(database: Database) -> None:
    guests = PostgresGuestRepository(database)
    wa_repo = PostgresWhatsAppRepository(database)
    wa_service = WhatsAppService(
        guests=guests,
        messages=wa_repo,
        gateway=_RecordingGateway(fail_phones={"21944440001"}),
        qr=SegnoQrCodeRenderer(),
        provider="meta",
    )
    invite = InviteService(
        guests=guests,
        qr=SegnoQrCodeRenderer(),
        event_info=load_event_info(Settings().event_info_path),
        secret=SecretStr("segredo-teste-rsvp-wa"),
        on_decline_notices=wa_service.request_decline_alert,
    )
    _ = await guests.create_family(
        GuestFamilyId(uuid7()),
        CreateGuestFamily(
            label="Família Resiliente",
            max_slots=2,
            members=(
                CreateGuestMember(
                    full_name="Chefe Resiliente", phone="21944440001", age_bracket=AgeBracket.ADULT, is_head=True
                ),
            ),
        ),
        invite_code="RES2L234",
        qr_token="qr_token_resiliente_1234567890abcdef",
        at=(await guests.get_settings()).updated_at,
    )
    cookie, session = await invite.enter("RES2L234")
    head_id = session.family.members[0].id
    with_comp = await invite.submit_rsvp(
        cookie,
        SubmitRsvp(
            actor_member_id=head_id,
            new_companions=(
                CompanionInput(full_name="Amigo Falha", age_bracket=AgeBracket.ADULT, phone="21944440002"),
            ),
        ),
    )
    comp = next(m for m in with_comp.family.members if not m.is_head)

    saved = await invite.submit_rsvp(
        cookie,
        SubmitRsvp(
            actor_member_id=comp.id,
            responses=(MemberRsvpInput(member_id=comp.id, rsvp_status=RsvpStatus.DECLINED),),
        ),
    )
    assert next(m for m in saved.family.members if m.id == comp.id).rsvp_status is RsvpStatus.DECLINED
    async with _alerts_running(wa_service):
        pass
    history = await wa_service.list_messages(before=None, limit=10)
    assert len(history.messages) == 1
    assert history.messages[0].status is WhatsAppMessageStatus.FAILED
    assert history.messages[0].error_detail == "http_429_meta_131048"


async def _declined_notice(guests: PostgresGuestRepository) -> RsvpDeclineNotice:
    family = await _campaign_family(guests, "21944441001", "21944441002")
    return RsvpDeclineNotice(family_id=family.id, declined_member=family.members[1], head_member=family.members[0])


async def test_decline_alert_waits_for_a_slow_meta_without_holding_the_guest(
    database: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    guests = PostgresGuestRepository(database)
    reached, answered = asyncio.Event(), asyncio.Event()

    class _SlowGateway(_RecordingGateway):
        @override
        async def send_template(self, request: WhatsAppSendRequest) -> WhatsAppSendResult:
            reached.set()
            _ = await answered.wait()
            return await super().send_template(request)

    service = WhatsAppService(
        guests=guests,
        messages=PostgresWhatsAppRepository(database),
        gateway=_SlowGateway(),
        qr=SegnoQrCodeRenderer(),
        provider="meta",
    )
    notice = await _declined_notice(guests)
    async with _alerts_running(service):
        # A chamada não é assíncrona: volta mesmo com a Meta parada.
        service.request_decline_alert((notice,))
        async with asyncio.timeout(5):
            _ = await reached.wait()
        monkeypatch.setattr("app.application.whatsapp._FINISH_ALERTS_SECONDS", 0.01)
        await service.finish_decline_alerts()
        assert "whatsapp_decline_alerts_abandoned" in caplog.text
        monkeypatch.undo()
        answered.set()
    (message,) = (await service.list_messages(before=None, limit=10)).messages
    assert message.status is WhatsAppMessageStatus.SENT


async def test_storage_failure_in_one_decline_alert_does_not_stop_the_next(
    database: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    guests = PostgresGuestRepository(database)
    service = WhatsAppService(
        guests=guests,
        messages=PostgresWhatsAppRepository(database),
        gateway=_RecordingGateway(),
        qr=SegnoQrCodeRenderer(),
        provider="meta",
    )
    notice = await _declined_notice(guests)
    healthy, calls = guests.get_active_round, 0

    async def flaky() -> RsvpRound:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise StorageError
        return await healthy()

    monkeypatch.setattr(guests, "get_active_round", flaky)
    async with _alerts_running(service):
        service.request_decline_alert((notice,))
        service.request_decline_alert((notice,))
    assert "whatsapp_decline_alert_storage_failed" in caplog.text
    assert len((await service.list_messages(before=None, limit=10)).messages) == 1


async def test_meta_webhook_challenge_status_progression_and_parar_opt_out(client: httpx.AsyncClient) -> None:
    challenge = await client.get(
        "/api/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": WHATSAPP_VERIFY_TOKEN, "hub.challenge": "desafio_123"},
    )
    assert challenge.status_code == 200
    assert challenge.text == "desafio_123"
    assert "text/plain" in challenge.headers["content-type"]

    created = await client.post(
        "/api/admin/guests/families",
        headers=ADMIN_COOKIE,
        json={
            "label": "Família Webhook",
            "max_slots": 3,
            "members": [
                {"full_name": "Luiza Hook", "phone": "21987654321", "age_bracket": "adult", "is_head": True},
                {"full_name": "Marcos Hook", "phone": "21912345678", "age_bracket": "adult", "is_head": False},
            ],
        },
    )
    assert created.status_code == 201
    dispatched = await client.post(
        "/api/admin/whatsapp/dispatch",
        headers=ADMIN_COOKIE,
        json={"template_name": "convite_inicial", "recipient_filter": "all_invited"},
    )
    assert dispatched.status_code == 200
    history_resp = await client.get("/api/admin/whatsapp/messages", headers=ADMIN_COOKIE)
    history = AdminWhatsAppMessagesView.model_validate_json(history_resp.content).messages
    meta_luiza = next(m.meta_message_id for m in history if m.phone == "21987654321")
    meta_marcos = next(m.meta_message_id for m in history if m.phone == "21912345678")
    assert meta_luiza is not None
    assert meta_marcos is not None

    webhook_body = json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "waba_1",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "statuses": [
                                    {"id": meta_luiza, "status": "delivered"},
                                    {"id": meta_luiza, "status": "read"},
                                    {"id": meta_luiza, "status": "sent"},
                                    {
                                        "id": meta_marcos,
                                        "status": "failed",
                                        "errors": [{"code": 131026, "title": "Message undeliverable"}],
                                    },
                                ],
                                "messages": [
                                    {"from": "552187654321", "type": "text", "text": {"body": "  parar  "}},
                                    {"from": "5521912345678", "type": "text", "text": {"body": "Confirmado!"}},
                                ],
                            },
                        }
                    ],
                }
            ],
        }
    ).encode()
    posted = await client.post(
        "/api/webhooks/whatsapp",
        content=webhook_body,
        headers={"X-Hub-Signature-256": _sign_meta(webhook_body), "Content-Type": "application/json"},
    )
    assert posted.status_code == 200
    assert posted.json() == {"received": True}

    updated_resp = await client.get("/api/admin/whatsapp/messages", headers=ADMIN_COOKIE)
    updated_history = AdminWhatsAppMessagesView.model_validate_json(updated_resp.content).messages
    by_phone = {m.phone: m for m in updated_history}
    assert by_phone["21987654321"].status is WhatsAppMessageStatus.READ
    assert by_phone["21912345678"].status is WhatsAppMessageStatus.FAILED
    assert by_phone["21912345678"].error_detail == "meta_error_131026"

    families_resp = await client.get("/api/admin/guests/families", headers=ADMIN_COOKIE)
    families = AdminGuestsListView.model_validate_json(families_resp.content).families
    members_by_phone = {m.phone: m for m in families[0].members}
    assert members_by_phone["21987654321"].whatsapp_opt_out is True
    assert members_by_phone["21912345678"].whatsapp_opt_out is False

    next_dispatch = await client.post(
        "/api/admin/whatsapp/dispatch",
        headers=ADMIN_COOKIE,
        json={"template_name": "lembrete_rodada", "recipient_filter": "all_invited"},
    )
    assert next_dispatch.status_code == 200
    next_summary = DispatchWhatsAppResult.model_validate_json(next_dispatch.content)
    assert next_summary.skipped_opt_out == 1
    assert next_summary.targeted == 1


async def test_meta_whatsapp_gateway_sends_template_and_uploads_qr_header() -> None:
    sent_requests: list[httpx.Request] = []

    def capture_msg(request: httpx.Request) -> httpx.Response:
        sent_requests.append(request)
        return httpx.Response(200, json={"messages": [{"id": "wamid.meta.real.1"}]})

    with respx.MockRouter(assert_all_called=True) as router:
        media_route = router.post("https://graph.facebook.com/v21.0/99887766/media").mock(
            return_value=httpx.Response(200, json={"id": "media_qr_1"})
        )
        _ = router.post("https://graph.facebook.com/v21.0/99887766/messages").mock(side_effect=capture_msg)
        async with httpx.AsyncClient() as http:
            gateway = MetaWhatsAppGateway(client=http, token=SecretStr("token-meta-secreto"), phone_id="99887766")
            result = await gateway.send_template(
                WhatsAppSendRequest(
                    message_id=WhatsAppMessageId(UUID(int=10)),
                    phone="21999990001",
                    template_name=WhatsAppTemplate.VESPERA_QRCODE,
                    body_parameters=("Maria", "https://nossafase.live/convite?c=ABCDEFGH&m=1"),
                    invite_url="https://nossafase.live/convite?c=ABCDEFGH&m=1",
                    header_image_png=b"\x89PNG\r\n\x1a\nfake",
                )
            )
    assert result.meta_message_id == "wamid.meta.real.1"
    assert media_route.called
    sent_json = body_of(sent_requests[0])
    assert sent_json["to"] == "5521999990001"
    assert sent_json["biz_opaque_callback_data"] == str(UUID(int=10))
    template = cast("dict[str, object]", sent_json["template"])
    assert template["name"] == "vespera_qrcode"
    components = cast("list[dict[str, object]]", template["components"])
    assert components[0] == {
        "type": "header",
        "parameters": [{"type": "image", "image": {"id": "media_qr_1"}}],
    }
    assert components[1]["type"] == "body"


async def test_meta_whatsapp_gateway_translates_http_and_network_errors() -> None:
    with respx.MockRouter(assert_all_called=False) as router:
        _ = router.post("https://graph.facebook.com/v21.0/11223344/messages").mock(
            side_effect=[
                httpx.Response(400, json={"error": {"code": 131047, "message": "Phone 21999990001 rejected"}}),
                httpx.ReadTimeout("timeout"),
            ]
        )
        async with httpx.AsyncClient() as http:
            gateway = MetaWhatsAppGateway(client=http, token=SecretStr("token-meta-secreto"), phone_id="11223344")
            req = WhatsAppSendRequest(
                message_id=WhatsAppMessageId(UUID(int=11)),
                phone="21999990001",
                template_name=WhatsAppTemplate.CONVITE_INICIAL,
                body_parameters=("Maria", "https://nossafase.live/convite?c=ABCDEFGH&m=1"),
                invite_url="https://nossafase.live/convite?c=ABCDEFGH&m=1",
            )
            with pytest.raises(WhatsAppDeliveryError) as first:
                _ = await gateway.send_template(req)
            assert first.value.reason == "http_400_meta_131047"
            assert "21999990001" not in first.value.reason

            with pytest.raises(WhatsAppDeliveryError) as second:
                _ = await gateway.send_template(req)
            assert second.value.reason == "ReadTimeout"


async def test_meta_whatsapp_gateway_media_and_malformed_response_errors() -> None:
    req_with_qr = WhatsAppSendRequest(
        message_id=WhatsAppMessageId(UUID(int=12)),
        phone="21999990001",
        template_name=WhatsAppTemplate.VESPERA_QRCODE,
        body_parameters=("Maria", "https://nossafase.live/convite?c=ABCDEFGH&m=1"),
        invite_url="https://nossafase.live/convite?c=ABCDEFGH&m=1",
        header_image_png=b"\x89PNG\r\n\x1a\nfake",
    )
    req_plain = WhatsAppSendRequest(
        message_id=WhatsAppMessageId(UUID(int=13)),
        phone="21999990001",
        template_name=WhatsAppTemplate.CONVITE_INICIAL,
        body_parameters=(),
        invite_url="https://nossafase.live/convite?c=ABCDEFGH&m=1",
    )
    with respx.MockRouter(assert_all_called=False) as router:
        _ = router.post("https://graph.facebook.com/v21.0/55667788/media").mock(
            side_effect=[
                httpx.ConnectError("offline"),
                httpx.Response(502, text="bad gateway"),
                httpx.Response(200, text="nao-e-json"),
                httpx.Response(200, json={"id": ""}),
            ]
        )
        _ = router.post("https://graph.facebook.com/v21.0/55667788/messages").mock(
            side_effect=[
                httpx.Response(500, text="erro"),
                httpx.Response(200, text="nao-e-json"),
                httpx.Response(200, json={"messages": []}),
            ]
        )
        async with httpx.AsyncClient() as http:
            gateway = MetaWhatsAppGateway(client=http, token=SecretStr("token-meta-secreto"), phone_id="55667788")
            for expected in ("media_ConnectError", "media_http_502", "invalid_media_response", "empty_media_id"):
                with pytest.raises(WhatsAppDeliveryError) as caught:
                    _ = await gateway.send_template(req_with_qr)
                assert caught.value.reason == expected
            for expected in ("http_500", "invalid_response", "missing_message_id"):
                with pytest.raises(WhatsAppDeliveryError) as caught:
                    _ = await gateway.send_template(req_plain)
                assert caught.value.reason == expected


async def test_webhook_accepts_big_batches_with_long_texts_and_still_applies_parar(
    client: httpx.AsyncClient,
) -> None:
    """Um aviso fora do comum não pode derrubar o lote: a Meta repetiria a mesma entrega, que falharia sempre."""
    created = await client.post(
        "/api/admin/guests/families",
        headers=ADMIN_COOKIE,
        json={
            "label": "Família Lote",
            "max_slots": 1,
            "members": [{"full_name": "Rita Lote", "phone": "21987650000", "age_bracket": "adult", "is_head": True}],
        },
    )
    assert created.status_code == 201
    failed = {"status": "failed", "errors": [{"code": 131026, "title": "x" * 121}] * 4}
    chatty = [{"from": "5521900000000", "text": {"body": "á" * 4096}} for _ in range(6)]
    value = {
        "statuses": [{"id": f"wamid.{'x' * 200}{index}", **failed} for index in range(6)],
        "messages": [*chatty, {"from": "5521987650000", "text": {"body": "PARAR"}}],
    }
    body = json.dumps({"object": "x" * 65, "entry": [{"changes": [{"value": value}] * 4}] * 4}).encode()
    assert len(body) > 32 * 1024
    posted = await client.post(
        "/api/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": _sign_meta(body), "Content-Type": "application/json"},
    )
    assert posted.status_code == 200, posted.text
    listed = await client.get("/api/admin/guests/families", headers=ADMIN_COOKIE)
    members = AdminGuestsListView.model_validate_json(listed.content).families[0].members
    assert members[0].whatsapp_opt_out is True


def test_webhook_parser_handles_buttons_interactive_malformed_and_cursors() -> None:
    assert not verify_meta_signature(b"{}", None, app_secret=b"segredo")
    assert not verify_meta_signature(b"{}", "sha256=abc", app_secret=b"")
    with pytest.raises(InvalidInputError):
        _ = parse_meta_webhook(b"{quebrado")

    payload = json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {"value": None},
                        {
                            "value": {
                                "statuses": [
                                    {"id": "", "status": "sent"},
                                    {"id": "wamid.ign", "status": "unknown_state"},
                                    {"id": "wamid.fail1", "status": "failed", "errors": []},
                                    {"id": "wamid.fail2", "status": "failed", "errors": [{"title": "Sem codigo"}]},
                                ],
                                "messages": [
                                    {"from": "5521999911111", "button": {"text": "PARAR"}},
                                    {
                                        "from": "21999922222",
                                        "interactive": {"button_reply": {"title": "Cancelar mensagens"}},
                                    },
                                    {"from": "552133334444", "text": {"body": "STOP"}},
                                    {"from": "123", "text": {"body": "PARAR"}},
                                    {"from": "5521988877777"},
                                ],
                            }
                        },
                    ]
                }
            ],
        }
    ).encode()
    parsed = parse_meta_webhook(payload)
    assert [(s.meta_message_id, s.error_detail) for s in parsed.status_updates] == [
        ("wamid.fail1", "delivery_failed"),
        ("wamid.fail2", "delivery_failed"),
    ]
    assert "21999911111" in parsed.opt_out_phones
    assert "2199911111" in parsed.opt_out_phones
    assert "21999922222" in parsed.opt_out_phones
    assert "2133334444" in parsed.opt_out_phones
    assert "21933334444" in parsed.opt_out_phones

    for bad_cursor in ("sem-underscore", "abc_01980000-0000-7000-8000-000000000001", "9" * 20 + "_0", "10_nao-uuid"):
        with pytest.raises(InvalidInputError):
            _ = parse_whatsapp_cursor(bad_cursor)
