"""Gestão de convidados, rodadas, contadores duplos, planilhas, promoção de compradores e fluxo /convite."""

import zipfile
from io import BytesIO
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import SecretStr, TypeAdapter

from app.api.routers.invite import GUEST_SESSION_COOKIE
from app.application.invite import InviteService
from app.domain.errors import UnauthorizedError
from app.domain.guests import (
    AgeBracket,
    CompanionInput,
    CreateGuestFamily,
    CreateGuestMember,
    GuestListStatus,
    MemberRsvpInput,
    RsvpDeclineNotice,
    RsvpStatus,
    SubmitRsvp,
)
from app.infra.config import Settings
from app.infra.db.guests import PostgresGuestRepository
from app.infra.event_info import load_event_info
from app.infra.qrcode import SegnoQrCodeRenderer
from tests.adversarial.support import assert_problem, submit
from tests.conftest import ADMIN_COOKIE, PLANNER_COOKIE

if TYPE_CHECKING:
    import httpx

    from tests.conftest import World

pytestmark = pytest.mark.anyio


_dict_adapter: TypeAdapter[dict[str, object]] = TypeAdapter(dict[str, object])
_list_adapter: TypeAdapter[list[dict[str, object]]] = TypeAdapter(list[dict[str, object]])


def _as_dict(response: httpx.Response) -> dict[str, object]:
    return _dict_adapter.validate_json(response.content)


def _as_list(value: object) -> list[dict[str, object]]:
    return _list_adapter.validate_python(value)


async def _seed_silva_family(client: httpx.AsyncClient) -> tuple[dict[str, object], list[dict[str, object]]]:
    created = await client.post(
        "/api/admin/guests/families",
        headers=PLANNER_COOKIE,
        json={
            "label": "Família Silva",
            "list_status": "invited",
            "priority": 1,
            "group_name": "Família Noivo",
            "max_slots": 4,
            "internal_notes": "Mesa próxima à pista",
            "members": [
                {"full_name": "Carlos Silva", "phone": "21999990001", "age_bracket": "adult", "is_head": True},
                {"full_name": "Lucas Silva", "age_bracket": "child"},
                {"full_name": "Bia Silva", "age_bracket": "baby"},
            ],
        },
    )
    assert created.status_code == 201
    family = _as_dict(created)
    return family, _as_list(family["members"])


async def test_settings_and_dual_counters_work_for_couple_and_planner(client: httpx.AsyncClient) -> None:
    initial = await client.get("/api/admin/event-settings", headers=PLANNER_COOKIE)
    assert initial.status_code == 200
    assert _as_dict(initial)["target_capacity"] == 150

    updated = await client.patch(
        "/api/admin/event-settings",
        headers=PLANNER_COOKIE,
        json={
            "target_capacity": 120,
            "weight_adult": "1.00",
            "weight_child": "0.50",
            "weight_baby": "0.00",
            "age_label_baby": "Bebê (0 a 5 anos)",
            "age_label_child": "Criança (6 a 10 anos)",
            "age_label_adult": "Adulto (11+ anos)",
        },
    )
    assert updated.status_code == 200
    assert _as_dict(updated)["target_capacity"] == 120

    _, members = await _seed_silva_family(client)
    waitlist = await client.post(
        "/api/admin/guests/families",
        headers=ADMIN_COOKIE,
        json={
            "label": "Família Espera",
            "list_status": "waitlist",
            "priority": 3,
            "group_name": "Trabalho",
            "max_slots": 2,
            "members": [{"full_name": "Pedro Espera", "phone": "21988880002", "age_bracket": "adult", "is_head": True}],
        },
    )
    assert waitlist.status_code == 201
    waitlist_id = str(_as_dict(waitlist)["id"])

    for member in members[:2]:
        patched = await client.patch(
            f"/api/admin/guests/members/{member['id']}",
            headers=PLANNER_COOKIE,
            json={
                "full_name": member["full_name"],
                "phone": member["phone"],
                "age_bracket": member["age_bracket"],
                "is_head": member["is_head"],
                "rsvp_status": "confirmed",
                "dietary_restrictions": "Sem lactose" if member["is_head"] else None,
                "whatsapp_opt_out": False,
            },
        )
        assert patched.status_code == 200

    summary = _as_dict(await client.get("/api/admin/guests/summary", headers=PLANNER_COOKIE))
    assert summary["target_capacity"] == 120
    assert summary["buffet_confirmed_slots"] == "1.50"
    assert summary["buffet_pending_slots"] == "0.00"
    assert summary["buffet_committed_slots"] == "1.50"
    assert summary["buffet_remaining_slots"] == "118.50"
    assert summary["physical_confirmed"] == 2
    assert summary["physical_pending"] == 1
    assert summary["physical_total"] == 3
    assert summary["waitlist_families"] == 1
    assert summary["waitlist_people"] == 1
    assert summary["awaiting_reconfirmation"] == 0

    promoted = _as_dict(await client.post(f"/api/admin/guests/families/{waitlist_id}/promote", headers=PLANNER_COOKIE))
    assert promoted["list_status"] == "invited"
    assert promoted["promoted_at"] is not None


async def test_rsvp_rounds_track_reconfirmation_and_activation(client: httpx.AsyncClient) -> None:
    rounds = await client.get("/api/admin/rsvp-rounds", headers=PLANNER_COOKIE)
    assert rounds.status_code == 200
    first_round = _as_list(_as_dict(rounds)["rounds"])[0]
    assert first_round["name"] == "Rodada 1"
    assert first_round["is_active"] is True

    _, members = await _seed_silva_family(client)
    for member in members[:2]:
        assert (
            await client.patch(
                f"/api/admin/guests/members/{member['id']}",
                headers=PLANNER_COOKIE,
                json={
                    "full_name": member["full_name"],
                    "phone": member["phone"],
                    "age_bracket": member["age_bracket"],
                    "is_head": member["is_head"],
                    "rsvp_status": "confirmed",
                },
            )
        ).status_code == 200

    round2 = await client.post(
        "/api/admin/rsvp-rounds", headers=PLANNER_COOKIE, json={"name": "Rodada 2", "activate": True}
    )
    assert round2.status_code == 201
    round2_id = str(_as_dict(round2)["id"])

    summary2 = _as_dict(await client.get("/api/admin/guests/summary", headers=PLANNER_COOKIE))
    assert summary2["awaiting_reconfirmation"] == 2
    reconfirm_list = _as_dict(
        await client.get("/api/admin/guests/families?needs_reconfirmation=true", headers=PLANNER_COOKIE)
    )
    assert len(_as_list(reconfirm_list["families"])) == 1

    assert (
        await client.post(f"/api/admin/rsvp-rounds/{first_round['id']}/activate", headers=PLANNER_COOKIE)
    ).status_code == 200
    assert (
        await client.post(f"/api/admin/rsvp-rounds/{round2_id}/activate", headers=PLANNER_COOKIE)
    ).status_code == 200
    _ = assert_problem(
        await client.post(f"/api/admin/rsvp-rounds/{uuid4()}/activate", headers=PLANNER_COOKIE), 404, "not-found"
    )


async def test_editing_a_guest_in_the_panel_is_not_an_answer(client: httpx.AsyncClient) -> None:
    _, members = await _seed_silva_family(client)
    statuses = dict(zip(("confirmed", "declined"), members, strict=False))

    async def save(member: dict[str, object], status: str, *, name: str) -> dict[str, object]:
        response = await client.patch(
            f"/api/admin/guests/members/{member['id']}",
            headers=PLANNER_COOKIE,
            json={
                "full_name": name,
                "phone": "21999990009",
                "age_bracket": member["age_bracket"],
                "is_head": member["is_head"],
                "rsvp_status": status,
            },
        )
        assert response.status_code == 200
        return _as_dict(response)

    answered = {status: await save(member, status, name="Antes") for status, member in statuses.items()}
    second = await client.post(
        "/api/admin/rsvp-rounds", headers=PLANNER_COOKIE, json={"name": "Rodada 2", "activate": True}
    )
    assert second.status_code == 201

    for status, member in statuses.items():
        edited = await save(member, status, name="Depois")
        assert edited["full_name"] == "Depois"
        assert edited["last_confirmed_round_id"] == answered[status]["last_confirmed_round_id"]
        assert edited["last_responded_at"] == answered[status]["last_responded_at"]
    summary = _as_dict(await client.get("/api/admin/guests/summary", headers=PLANNER_COOKIE))
    assert summary["awaiting_reconfirmation"] == 1

    # Mudar a resposta pelo painel continua valendo na rodada atual.
    changed = await save(statuses["declined"], "confirmed", name="Depois")
    assert changed["last_confirmed_round_id"] == _as_dict(second)["id"]


async def test_family_member_crud_constraints_and_admin_reactivation(client: httpx.AsyncClient) -> None:
    created = _as_dict(
        await client.post(
            "/api/admin/guests/families",
            headers=ADMIN_COOKIE,
            json={
                "label": "Família Souza",
                "max_slots": 2,
                "members": [
                    {"full_name": "Ana Souza", "phone": "21977771111", "age_bracket": "adult", "is_head": True}
                ],
            },
        )
    )
    family_id = str(created["id"])
    head_id = str(_as_list(created["members"])[0]["id"])

    dup_head = await client.post(
        f"/api/admin/guests/families/{family_id}/members",
        headers=ADMIN_COOKIE,
        json={"full_name": "Bruno Souza", "phone": "21977772222", "age_bracket": "adult", "is_head": True},
    )
    _ = assert_problem(dup_head, 409, "head-already-exists")

    added = await client.post(
        f"/api/admin/guests/families/{family_id}/members",
        headers=ADMIN_COOKIE,
        json={"full_name": "Bruno Souza", "phone": "21977772222", "age_bracket": "adult", "is_head": False},
    )
    assert added.status_code == 201
    bruno_id = str(_as_dict(added)["id"])

    overflow = await client.post(
        f"/api/admin/guests/families/{family_id}/members",
        headers=ADMIN_COOKIE,
        json={"full_name": "Caio Souza", "age_bracket": "baby"},
    )
    _ = assert_problem(overflow, 409, "slots-exceeded")

    shrink = await client.patch(
        f"/api/admin/guests/families/{family_id}",
        headers=ADMIN_COOKIE,
        json={
            "label": "Família Souza",
            "list_status": "invited",
            "priority": 1,
            "group_name": "Amigos",
            "max_slots": 1,
        },
    )
    _ = assert_problem(shrink, 409, "slots-exceeded")

    transfer = await client.patch(
        f"/api/admin/guests/members/{bruno_id}",
        headers=ADMIN_COOKIE,
        json={
            "full_name": "Bruno Souza",
            "phone": "21977772222",
            "age_bracket": "adult",
            "is_head": True,
            "rsvp_status": "pending",
        },
    )
    assert transfer.status_code == 200
    assert _as_dict(transfer)["is_head"] is True

    found_by_phone = _as_dict(
        await client.get("/api/admin/guests/families?q=21977772222&priority=2&group=Geral", headers=ADMIN_COOKIE)
    )
    assert len(_as_list(found_by_phone["families"])) == 1
    assert (await client.delete(f"/api/admin/guests/members/{head_id}", headers=ADMIN_COOKIE)).status_code == 204
    assert (await client.delete(f"/api/admin/guests/families/{family_id}", headers=ADMIN_COOKIE)).status_code == 204
    _ = assert_problem(
        await client.delete(f"/api/admin/guests/families/{family_id}", headers=ADMIN_COOKIE), 404, "not-found"
    )


async def test_buyer_one_click_promotion_links_family_and_forbids_planner(client: httpx.AsyncClient) -> None:
    created_order = await submit(client)
    assert created_order.status_code == 201
    buyers_page = _as_dict(await client.get("/api/admin/buyers", headers=ADMIN_COOKIE))
    buyer = _as_list(buyers_page["buyers"])[0]
    buyer_id = str(buyer["id"])

    forbidden = await client.post(
        f"/api/admin/buyers/{buyer_id}/promote",
        headers=PLANNER_COOKIE,
        json={"list_status": "invited", "priority": 1, "group_name": "Amigos", "max_slots": 2},
    )
    _ = assert_problem(forbidden, 403, "forbidden")

    promoted = await client.post(
        f"/api/admin/buyers/{buyer_id}/promote",
        headers=ADMIN_COOKIE,
        json={"list_status": "waitlist", "priority": 2, "group_name": "Amigos", "max_slots": 3},
    )
    assert promoted.status_code == 201
    body = _as_dict(promoted)
    assert body["buyer_id"] == buyer_id
    family = body["family"]
    assert isinstance(family, dict)
    assert family["list_status"] == "waitlist"

    again = await client.post(
        f"/api/admin/buyers/{buyer_id}/promote",
        headers=ADMIN_COOKIE,
        json={"list_status": "invited", "priority": 1, "group_name": "Amigos", "max_slots": 2},
    )
    _ = assert_problem(again, 409, "buyer-already-linked")


async def _enter_oliveira_family(client: httpx.AsyncClient) -> tuple[dict[str, str], str]:
    created = _as_dict(
        await client.post(
            "/api/admin/guests/families",
            headers=ADMIN_COOKIE,
            json={
                "label": "Família Oliveira",
                "list_status": "invited",
                "max_slots": 3,
                "internal_notes": "Segredo só do painel",
                "members": [
                    {"full_name": "João Oliveira", "phone": "21988881111", "age_bracket": "adult", "is_head": True}
                ],
            },
        )
    )
    invite_code = str(created["invite_code"])
    head_id = str(_as_list(created["members"])[0]["id"])
    entered = await client.post("/api/invite/enter", json={"invite_code": invite_code.lower()})
    assert entered.status_code == 200
    cookie = entered.cookies.get(GUEST_SESSION_COOKIE)
    assert cookie is not None
    assert "Segredo só do painel" not in entered.text
    session = _as_dict(entered)
    assert isinstance(session["event_info"], dict)
    assert session["event_info"]["venue_name"] == "Espaço Exemplo Eventos"
    return {"Cookie": f"{GUEST_SESSION_COOKIE}={cookie}"}, head_id


async def test_invite_entry_waitlist_isolation_and_qr_rendering(client: httpx.AsyncClient) -> None:
    waitlist = _as_dict(
        await client.post(
            "/api/admin/guests/families",
            headers=ADMIN_COOKIE,
            json={"label": "Família Fila", "list_status": "waitlist", "max_slots": 1},
        )
    )
    _ = assert_problem(
        await client.post("/api/invite/enter", json={"invite_code": waitlist["invite_code"]}), 404, "not-found"
    )
    _ = assert_problem(await client.post("/api/invite/enter", json={"invite_code": "ZZZZZZZZ"}), 404, "not-found")

    guest_headers, _ = await _enter_oliveira_family(client)
    assert (await client.get("/api/invite/session", headers=guest_headers)).status_code == 200
    png = await client.get("/api/invite/qr.png", headers=guest_headers)
    assert png.status_code == 200
    assert png.headers["content-type"] == "image/png"
    assert png.content.startswith(b"\x89PNG\r\n\x1a\n")
    svg = await client.get("/api/invite/qr.svg", headers=guest_headers)
    assert svg.status_code == 200
    assert svg.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in svg.content

    logout = await client.post("/api/invite/logout")
    assert logout.status_code == 204
    assert GUEST_SESSION_COOKIE in logout.headers.get("set-cookie", "")


async def test_invite_rsvp_companions_slots_lock_and_admin_reactivation(client: httpx.AsyncClient) -> None:
    guest_headers, head_id = await _enter_oliveira_family(client)
    rsvp = await client.put(
        "/api/invite/rsvp",
        headers=guest_headers,
        json={
            "actor_member_id": head_id,
            "responses": [{"member_id": head_id, "rsvp_status": "confirmed", "dietary_restrictions": "Vegetariano"}],
            "new_companions": [
                {"full_name": "Paula Oliveira", "age_bracket": "adult", "phone": "21988882222"},
                {"full_name": "Bento Oliveira", "age_bracket": "baby"},
            ],
        },
    )
    assert rsvp.status_code == 200
    rsvp_family = _dict_adapter.validate_python(_as_dict(rsvp)["family"])
    members = _as_list(rsvp_family["members"])
    assert len(members) == 3

    extra = await client.put(
        "/api/invite/rsvp",
        headers=guest_headers,
        json={"new_companions": [{"full_name": "Extra", "age_bracket": "child"}]},
    )
    _ = assert_problem(extra, 409, "slots-exceeded")

    paula = next(m for m in members if m["full_name"] == "Paula Oliveira")
    assert (
        await client.put(
            "/api/invite/rsvp",
            headers=guest_headers,
            json={
                "actor_member_id": paula["id"],
                "responses": [{"member_id": paula["id"], "rsvp_status": "declined"}],
            },
        )
    ).status_code == 200
    _ = assert_problem(
        await client.put(
            "/api/invite/rsvp",
            headers=guest_headers,
            json={
                "actor_member_id": paula["id"],
                "responses": [{"member_id": paula["id"], "rsvp_status": "confirmed"}],
            },
        ),
        409,
        "rsvp-locked",
    )

    reactivated = await client.patch(
        f"/api/admin/guests/members/{paula['id']}",
        headers=PLANNER_COOKIE,
        json={
            "full_name": "Paula Oliveira",
            "phone": "21988882222",
            "age_bracket": "adult",
            "is_head": False,
            "rsvp_status": "confirmed",
        },
    )
    assert reactivated.status_code == 200
    assert _as_dict(reactivated)["rsvp_status"] == "confirmed"


async def test_companion_decline_hook_enforces_exact_four_conditions(world: World) -> None:
    """Gancho da Fase 4 só dispara quando adulto não-chefe, cadastrado pelo chefe, recusa sem ser o próprio chefe."""
    captured: list[tuple[RsvpDeclineNotice, ...]] = []

    async def on_notices(notices: tuple[RsvpDeclineNotice, ...]) -> None:
        captured.append(notices)

    repo = PostgresGuestRepository(world.database)
    service = InviteService(
        guests=repo,
        qr=SegnoQrCodeRenderer(),
        event_info=load_event_info(Settings().event_info_path),
        secret=SecretStr("segredo-hook"),
        on_decline_notices=on_notices,
    )
    family = await world.guests.create_family(
        CreateGuestFamily(
            label="Família Gancho",
            list_status=GuestListStatus.INVITED,
            max_slots=4,
            members=(
                CreateGuestMember(full_name="Chefe", phone="21970001111", age_bracket=AgeBracket.ADULT, is_head=True),
                CreateGuestMember(
                    full_name="Adulto Admin", phone="21970002222", age_bracket=AgeBracket.ADULT, is_head=False
                ),
            ),
        )
    )
    token, _ = await service.enter(family.invite_code)
    head = next(m for m in family.members if m.is_head)
    admin_adult = next(m for m in family.members if not m.is_head)

    after_add = await service.submit_rsvp(
        token,
        SubmitRsvp(
            actor_member_id=head.id,
            new_companions=(
                CompanionInput(full_name="Acompanhante Chefe", age_bracket=AgeBracket.ADULT, phone="21970003333"),
                CompanionInput(full_name="Outro Acompanhante", age_bracket=AgeBracket.ADULT, phone="21970004444"),
            ),
        ),
    )
    comp1 = next(m for m in after_add.family.members if m.full_name == "Acompanhante Chefe")
    comp2 = next(m for m in after_add.family.members if m.full_name == "Outro Acompanhante")

    _ = await service.submit_rsvp(
        token,
        SubmitRsvp(
            actor_member_id=admin_adult.id,
            responses=(MemberRsvpInput(member_id=admin_adult.id, rsvp_status=RsvpStatus.DECLINED),),
        ),
    )
    assert captured == []

    _ = await service.submit_rsvp(
        token,
        SubmitRsvp(
            actor_member_id=head.id,
            responses=(MemberRsvpInput(member_id=comp2.id, rsvp_status=RsvpStatus.DECLINED),),
        ),
    )
    assert captured == []

    _ = await service.submit_rsvp(
        token,
        SubmitRsvp(
            actor_member_id=comp1.id,
            responses=(MemberRsvpInput(member_id=comp1.id, rsvp_status=RsvpStatus.DECLINED),),
        ),
    )
    assert len(captured) == 1
    assert captured[0][0].declined_member.id == comp1.id
    assert captured[0][0].head_member is not None
    assert captured[0][0].head_member.id == head.id


async def test_spreadsheet_template_preview_commit_and_export(client: httpx.AsyncClient) -> None:
    template = await client.get("/api/admin/guests/template.xlsx", headers=PLANNER_COOKIE)
    assert template.status_code == 200
    assert template.content.startswith(b"PK\x03\x04")

    preview = _as_dict(
        await client.post(
            "/api/admin/guests/import/preview?filename=modelo.xlsx",
            headers=PLANNER_COOKIE,
            content=template.content,
        )
    )
    assert preview["new_families"] == 1
    assert preview["new_members"] == 2
    assert preview["errors"] == []

    committed = _as_dict(
        await client.post(
            "/api/admin/guests/import/commit?filename=modelo.xlsx",
            headers=PLANNER_COOKIE,
            content=template.content,
        )
    )
    assert committed["new_families"] == 1

    csv_payload = (
        "Familia;Grupo;Prioridade (1-4);Lista (convidado/espera);Vagas_Totais;"
        "Nome_Convidado;Chefe (S/N);Faixa_Etaria (adulto/crianca/bebe);Telefone;Notas_Internas\r\n"
        "Família Silva;Família Noivo;1;convidado;4;Carlos Silva;S;adulto;21999990001;=SUM(A1:A2)\r\n"
        "Família Nova;Amigos;2;espera;2;Marina Costa;S;adulto;21999995555;Nota ok\r\n"
    ).encode()
    csv_preview = _as_dict(
        await client.post(
            "/api/admin/guests/import/preview?filename=lista.csv", headers=PLANNER_COOKIE, content=csv_payload
        )
    )
    assert csv_preview["new_families"] == 1
    assert csv_preview["updated_families"] == 1
    assert csv_preview["new_members"] == 1
    assert csv_preview["updated_members"] == 1
    assert csv_preview["errors"] == []

    assert (
        await client.post(
            "/api/admin/guests/import/commit?filename=lista.csv", headers=PLANNER_COOKIE, content=csv_payload
        )
    ).status_code == 200

    exported_csv = await client.get("/api/admin/guests/export?format=csv", headers=PLANNER_COOKIE)
    assert exported_csv.status_code == 200
    assert "'=SUM(A1:A2)" in exported_csv.text
    exported_xlsx = await client.get(
        "/api/admin/guests/export?format=xlsx&list_status=waitlist", headers=PLANNER_COOKIE
    )
    assert exported_xlsx.status_code == 200
    assert exported_xlsx.content.startswith(b"PK\x03\x04")


async def test_spreadsheet_rejects_bad_rows_xxe_and_accepts_large_import(client: httpx.AsyncClient) -> None:
    bad_csv = b"Familia,Nome_Convidado,Faixa_Etaria,Telefone\nFam X,Adulto Sem Fone,adulto,\n"
    bad_preview = _as_dict(
        await client.post("/api/admin/guests/import/preview?filename=bad.csv", headers=PLANNER_COOKIE, content=bad_csv)
    )
    assert len(_as_list(bad_preview["errors"])) == 1
    _ = assert_problem(
        await client.post("/api/admin/guests/import/commit?filename=bad.csv", headers=PLANNER_COOKIE, content=bad_csv),
        422,
        "validation",
    )

    xxe_buf = BytesIO()
    with zipfile.ZipFile(xxe_buf, "w") as zf:
        zf.writestr("xl/workbook.xml", '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><foo>&xxe;</foo>')
    _ = assert_problem(
        await client.post(
            "/api/admin/guests/import/preview?filename=evil.xlsx", headers=PLANNER_COOKIE, content=xxe_buf.getvalue()
        ),
        422,
        "invalid-spreadsheet",
    )

    big_wb = Workbook()
    sheet = big_wb.active
    assert isinstance(sheet, Worksheet)
    _ = sheet.append(
        [
            "Familia",
            "Grupo",
            "Prioridade (1-4)",
            "Lista (convidado/espera)",
            "Vagas_Totais",
            "Nome_Convidado",
            "Chefe (S/N)",
            "Faixa_Etaria (adulto/crianca/bebe)",
            "Telefone",
            "Notas_Internas",
        ]
    )
    for idx in range(700):
        _ = sheet.append(
            [
                f"Família Grande {idx}",
                "Amigos",
                2,
                "invited",
                2,
                f"Convidado {idx}",
                "S",
                "adulto",
                f"2198000{idx:04d}",
                f"Obs-{idx:04d}-{uuid4()}",
            ]
        )
    big_buf = BytesIO()
    big_wb.save(big_buf)
    big_bytes = big_buf.getvalue()
    assert len(big_bytes) > 32 * 1024
    big_preview = await client.post(
        "/api/admin/guests/import/preview?filename=grande.xlsx", headers=PLANNER_COOKIE, content=big_bytes
    )
    assert big_preview.status_code == 200
    assert _as_dict(big_preview)["new_families"] == 700


async def test_a_guest_cookie_outside_ascii_is_refused_and_not_an_error(world: World) -> None:
    family = await world.guests.create_family(
        CreateGuestFamily(
            label="Silva",
            list_status=GuestListStatus.INVITED,
            priority=1,
            group_name="Amigos",
            max_slots=1,
            members=(CreateGuestMember(full_name="Ana", phone="21970001111", is_head=True),),
        )
    )
    with pytest.raises(UnauthorizedError):
        _ = await world.invite.authenticate(f"{family.id}.\xe9")
