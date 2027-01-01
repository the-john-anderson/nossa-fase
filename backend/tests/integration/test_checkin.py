"""Integração do check-in offline da recepção: PINs 24h, isolamento, snapshot e sync idempotente."""

import hashlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4, uuid7

import pytest
import time_machine

from app.api.checkin_schemas import AdminCheckinPinsView
from app.api.routers.checkin import CHECKIN_SESSION_COOKIE
from app.domain.checkin import (
    CheckinAction,
    CheckinSession,
    CheckinSnapshot,
    CheckinSummary,
    CheckinSyncResult,
    IssuedCheckinPin,
)
from app.domain.errors import UnauthorizedError
from app.domain.guests import AgeBracket, CreateGuestFamily, CreateGuestMember, GuestFamily, GuestListStatus
from tests.conftest import ADMIN_COOKIE, PLANNER_COOKIE

if TYPE_CHECKING:
    import httpx

    from tests.conftest import World

pytestmark = pytest.mark.anyio


async def _seed_family(
    world: World,
    *,
    label: str = "Família Recepção",
    list_status: GuestListStatus = GuestListStatus.INVITED,
    phone: str = "21999997701",
) -> GuestFamily:
    return await world.guests.create_family(
        CreateGuestFamily(
            label=label,
            list_status=list_status,
            priority=1,
            group_name="Amigos",
            max_slots=3,
            members=(
                CreateGuestMember(
                    full_name="Ana Recepção",
                    phone=phone,
                    age_bracket=AgeBracket.ADULT,
                    is_head=True,
                    dietary_restrictions="Sem glúten",
                ),
                CreateGuestMember(
                    full_name="Pedro Recepção",
                    phone="21999997702",
                    age_bracket=AgeBracket.ADULT,
                    is_head=False,
                ),
            ),
        )
    )


def _cookie_header(value: str) -> dict[str, str]:
    return {"Cookie": f"{CHECKIN_SESSION_COOKIE}={value}"}


async def _open_checkin_session(
    client: httpx.AsyncClient, *, label: str = "Tablet 1"
) -> tuple[IssuedCheckinPin, dict[str, str]]:
    created = await client.post("/api/admin/checkin/pins", headers=ADMIN_COOKIE, json={"label": label})
    assert created.status_code == 201
    issued = IssuedCheckinPin.model_validate_json(created.content)
    auth = await client.post("/api/checkin/auth", json={"pin": issued.pin})
    assert auth.status_code == 200
    cookie = _cookie_header(auth.cookies.get(CHECKIN_SESSION_COOKIE) or "")
    client.cookies.clear()
    return issued, cookie


async def test_pin_lifecycle_and_rbac_for_couple_and_planner(client: httpx.AsyncClient) -> None:
    created = await client.post(
        "/api/admin/checkin/pins",
        headers=PLANNER_COOKIE,
        json={"label": "Equipe Glauce - Entrada"},
    )
    assert created.status_code == 201
    issued = IssuedCheckinPin.model_validate_json(created.content)
    assert len(issued.pin) == 8
    assert issued.pin.isdigit()
    assert issued.record.label == "Equipe Glauce - Entrada"
    assert issued.record.revoked_at is None
    assert issued.record.expires_at > issued.record.created_at

    listed = await client.get("/api/admin/checkin/pins", headers=ADMIN_COOKIE)
    assert listed.status_code == 200
    pins_view = AdminCheckinPinsView.model_validate_json(listed.content)
    assert len(pins_view.pins) == 1
    assert pins_view.pins[0].id == issued.record.id
    assert issued.pin not in listed.text

    # Autentica com o PIN (aceita hífen/espaço na digitação).
    formatted_pin = f"{issued.pin[:4]}-{issued.pin[4:]}"
    auth = await client.post("/api/checkin/auth", json={"pin": formatted_pin})
    assert auth.status_code == 200
    session = CheckinSession.model_validate_json(auth.content)
    assert session.pin_id == issued.record.id
    assert session.operator_label == "Equipe Glauce - Entrada"
    cookie = _cookie_header(auth.cookies.get(CHECKIN_SESSION_COOKIE) or "")
    client.cookies.clear()

    # Isolamento estrito: o cookie do check-in nunca abre rotas administrativas.
    admin_paths = (
        "/api/admin/summary",
        "/api/admin/orders",
        "/api/admin/guests/families",
        "/api/admin/checkin/pins",
    )
    for admin_path in admin_paths:
        assert (await client.get(admin_path, headers=cookie)).status_code == 401

    # Revogar o PIN invalida a sessão imediatamente.
    revoked = await client.delete(f"/api/admin/checkin/pins/{issued.record.id}", headers=PLANNER_COOKIE)
    assert revoked.status_code == 204
    assert (await client.get("/api/checkin/snapshot", headers=cookie)).status_code == 401
    assert (await client.post("/api/checkin/auth", json={"pin": issued.pin})).status_code == 401
    assert (await client.delete(f"/api/admin/checkin/pins/{uuid7()}", headers=ADMIN_COOKIE)).status_code == 404


async def test_pin_expires_after_24_hours_and_invalid_cookies_are_rejected(client: httpx.AsyncClient) -> None:
    start = datetime(2027, 5, 29, 14, 0, tzinfo=UTC)
    with time_machine.travel(start, tick=False) as traveller:
        issued, cookie = await _open_checkin_session(client, label="Portaria")

        # Cookie ausente, malformado ou adulterado -> 401.
        for bad in ("", "nao-tem-ponto", "nao-uuid.assinatura", f"{issued.record.id}.{'0' * 64}"):
            res = await client.get("/api/checkin/snapshot", headers=_cookie_header(bad))
            assert res.status_code == 401

        # Avança 24h + 1s: PIN expira automaticamente.
        traveller.move_to(start + timedelta(hours=24, seconds=1))
        assert (await client.get("/api/checkin/snapshot", headers=cookie)).status_code == 401
        assert (await client.post("/api/checkin/auth", json={"pin": issued.pin})).status_code == 401


async def test_a_reception_cookie_outside_ascii_is_refused_and_not_an_error(
    client: httpx.AsyncClient, world: World
) -> None:
    issued, _ = await _open_checkin_session(client)
    with pytest.raises(UnauthorizedError):
        _ = await world.checkin.verify_session(f"{issued.record.id}.\xe9")


async def test_snapshot_includes_qr_hash_and_excludes_archived(client: httpx.AsyncClient, world: World) -> None:
    invited = await _seed_family(world, label="Família Souza", list_status=GuestListStatus.INVITED)
    waitlist = await _seed_family(
        world, label="Família Espera", list_status=GuestListStatus.WAITLIST, phone="21999997709"
    )
    archived = await _seed_family(
        world, label="Família Arquivada", list_status=GuestListStatus.ARCHIVED, phone="21999997710"
    )
    _, cookie = await _open_checkin_session(client, label="Tablet 1")

    snap_res = await client.get("/api/checkin/snapshot", headers=cookie)
    assert snap_res.status_code == 200
    snap = CheckinSnapshot.model_validate_json(snap_res.content)
    assert snap.operator_label == "Tablet 1"
    family_ids = {f.id for f in snap.families}
    assert invited.id in family_ids
    assert waitlist.id in family_ids
    assert archived.id not in family_ids

    invited_snap = next(f for f in snap.families if f.id == invited.id)
    assert invited_snap.qr_code_hash == hashlib.sha256(f"NF1:{invited.qr_token}".encode()).hexdigest()
    assert all(not m.checked_in for m in invited_snap.members)


async def test_idempotent_sync_conflict_resolution_exceptional_and_logout(
    client: httpx.AsyncClient, world: World
) -> None:
    invited = await _seed_family(world, label="Família Souza")
    head, companion = invited.members[0], invited.members[1]
    _, cookie = await _open_checkin_session(client, label="Tablet 1")

    # Dispositivo A registra chegada; Dispositivo B desfaz mais tarde; reenvio do mesmo event_id é idempotente.
    t1 = datetime(2027, 5, 29, 18, 10, tzinfo=UTC)
    t2 = datetime(2027, 5, 29, 18, 12, tzinfo=UTC)
    t3 = datetime(2027, 5, 29, 18, 15, tzinfo=UTC)
    ev_in_head, ev_in_comp, ev_undo_comp, ev_exc, ev_orphan = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()

    first_event = {
        "event_id": str(ev_in_head),
        "action": CheckinAction.CHECK_IN.value,
        "family_id": str(invited.id),
        "member_id": str(head.id),
        "device_id": "tablet-a",
        "occurred_at": t1.isoformat(),
    }
    sync_1 = await client.post(
        "/api/checkin/sync",
        headers=cookie,
        json={
            "events": [
                first_event,
                {
                    "event_id": str(ev_in_comp),
                    "action": CheckinAction.CHECK_IN.value,
                    "member_id": str(companion.id),
                    "device_id": "tablet-a",
                    "occurred_at": t1.isoformat(),
                },
                {
                    "event_id": str(ev_exc),
                    "action": CheckinAction.EXCEPTIONAL_ENTRY.value,
                    "exceptional_name": "Tio Carlos",
                    "exceptional_notes": "Chegou com a família Souza",
                    "device_id": "tablet-a",
                    "occurred_at": t2.isoformat(),
                },
                {
                    "event_id": str(ev_orphan),
                    "action": CheckinAction.CHECK_IN.value,
                    "member_id": str(uuid7()),
                    "device_id": "tablet-a",
                    "occurred_at": t2.isoformat(),
                },
            ],
            "since": None,
        },
    )
    assert sync_1.status_code == 200
    res_1 = CheckinSyncResult.model_validate_json(sync_1.content)
    assert set(res_1.accepted_ids) == {ev_in_head, ev_in_comp, ev_exc, ev_orphan}
    assert {e.event_id for e in res_1.delta_events} == {ev_in_head, ev_in_comp, ev_exc}

    sync_2 = await client.post(
        "/api/checkin/sync",
        headers=cookie,
        json={
            "events": [
                first_event,
                {
                    "event_id": str(ev_undo_comp),
                    "action": CheckinAction.UNDO_CHECK_IN.value,
                    "member_id": str(companion.id),
                    "device_id": "tablet-b",
                    "occurred_at": t3.isoformat(),
                },
            ],
            "since": res_1.server_time.isoformat(),
        },
    )
    assert sync_2.status_code == 200
    res_2 = CheckinSyncResult.model_validate_json(sync_2.content)
    assert set(res_2.accepted_ids) == {ev_in_head, ev_undo_comp}
    assert any(e.event_id == ev_undo_comp for e in res_2.delta_events)

    snap = CheckinSnapshot.model_validate_json((await client.get("/api/checkin/snapshot", headers=cookie)).content)
    by_id = {m.id: m for m in next(f for f in snap.families if f.id == invited.id).members}
    assert by_id[head.id].checked_in is True
    assert by_id[head.id].last_event_at == t1
    assert by_id[companion.id].checked_in is False
    assert by_id[companion.id].last_event_at == t3
    assert [e.exceptional_name for e in snap.exceptional_entries] == ["Tio Carlos"]

    summary = CheckinSummary.model_validate_json(
        (await client.get("/api/admin/checkin/summary", headers=PLANNER_COOKIE)).content
    )
    assert (summary.checked_in_members, summary.total_invited_members, summary.exceptional_count) == (1, 2, 1)
    assert len(summary.recent_events) == 4

    logout = await client.post("/api/checkin/logout", headers=cookie)
    assert logout.status_code == 204
    assert "max-age=0" in (logout.headers.get("set-cookie") or "").lower()


async def test_sync_validation_rejects_contradictory_events(client: httpx.AsyncClient) -> None:
    _, cookie = await _open_checkin_session(client, label="Entrada")

    invalid_events: list[dict[str, object]] = [
        {
            "event_id": str(uuid4()),
            "action": "check_in",
            "device_id": "tablet-1",
            "occurred_at": datetime.now(UTC).isoformat(),
        },
        {
            "event_id": str(uuid4()),
            "action": "check_in",
            "member_id": str(uuid7()),
            "exceptional_name": "Fulano",
            "device_id": "tablet-1",
            "occurred_at": datetime.now(UTC).isoformat(),
        },
        {
            "event_id": str(uuid4()),
            "action": "exceptional_entry",
            "device_id": "tablet-1",
            "occurred_at": datetime.now(UTC).isoformat(),
        },
        {
            "event_id": str(uuid4()),
            "action": "exceptional_entry",
            "member_id": str(uuid7()),
            "exceptional_name": "Fulano",
            "device_id": "tablet-1",
            "occurred_at": datetime.now(UTC).isoformat(),
        },
        {
            "event_id": str(uuid4()),
            "action": "exceptional_entry",
            "exceptional_name": "Fulano",
            "device_id": "tablet-1",
            "occurred_at": "2027-05-29T18:00:00",
        },
    ]
    for event in invalid_events:
        res = await client.post("/api/checkin/sync", headers=cookie, json={"events": [event]})
        assert res.status_code == 422, event


def _arrival(name: str, occurred_at: datetime) -> dict[str, object]:
    return {
        "event_id": str(uuid4()),
        "action": CheckinAction.EXCEPTIONAL_ENTRY.value,
        "exceptional_name": name,
        "device_id": "tablet-a",
        "occurred_at": occurred_at.isoformat(),
    }


async def _sync(
    client: httpx.AsyncClient, cookie: dict[str, str], events: list[dict[str, object]], since: datetime | None
) -> CheckinSyncResult:
    response = await client.post(
        "/api/checkin/sync",
        headers=cookie,
        json={"events": events, "since": None if since is None else since.isoformat()},
    )
    assert response.status_code == 200
    return CheckinSyncResult.model_validate_json(response.content)


async def test_sync_redelivers_an_event_committed_after_another_device_synced(client: httpx.AsyncClient) -> None:
    start = datetime(2027, 5, 29, 18, 0, tzinfo=UTC)
    with time_machine.travel(start, tick=False) as traveller:
        _, cookie = await _open_checkin_session(client)
        # O aparelho B sincroniza às 18:00:02 sem ver o evento de A, marcado 18:00:01 e confirmado no banco depois.
        traveller.move_to(start + timedelta(seconds=2))
        device_b = await _sync(client, cookie, [], None)
        assert device_b.delta_events == ()
        traveller.move_to(start + timedelta(seconds=1))
        late = await _sync(client, cookie, [_arrival("Tia Atrasada", start)], None)

        traveller.move_to(start + timedelta(seconds=30))
        caught_up = await _sync(client, cookie, [], device_b.server_time)
        assert [event.event_id for event in caught_up.delta_events] == list(late.accepted_ids)
        assert caught_up.delta_truncated is False

        # Passada a folga, o evento antigo não é mais reenviado.
        traveller.move_to(start + timedelta(minutes=5))
        later = await _sync(client, cookie, [], start + timedelta(minutes=4))
        assert later.delta_events == ()


async def test_sync_tells_the_device_when_the_delta_does_not_fit(client: httpx.AsyncClient) -> None:
    start = datetime(2027, 5, 29, 18, 0, tzinfo=UTC)
    with time_machine.travel(start, tick=False) as traveller:
        _, cookie = await _open_checkin_session(client)
        for batch in range(19):
            traveller.move_to(start + timedelta(seconds=batch))
            _ = await _sync(client, cookie, [_arrival(f"Visita {batch}-{n}", start) for n in range(25)], start)
        full = await _sync(client, cookie, [_arrival(f"Visita 19-{n}", start) for n in range(25)], start)
        assert len(full.delta_events) == 500
        assert full.delta_truncated is False

        for since in (start, None):
            over = await _sync(client, cookie, [_arrival("Mais uma", start)], since)
            assert len(over.delta_events) == 500
            assert over.delta_truncated is True
