"""O esquema do PostgreSQL: como as migrações entram, o que as restrições recusam e se as consultas usam os índices."""

import logging
import traceback
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING, Annotated, Final
from uuid import UUID, uuid7

import httpx
import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow, dict_row
from psycopg.sql import SQL, Identifier, Placeholder
from pydantic import BaseModel, Field, SecretStr

from app.domain.checkin import CheckinAction
from app.domain.errors import StorageError
from app.domain.guests import AddedBy, AgeBracket, GuestFamilyId, GuestListStatus, GuestMemberId, RsvpStatus
from app.domain.models import (
    PAYMENT_EMAILS,
    AdminRole,
    Boleto,
    BuyerCursor,
    BuyerId,
    BuyerStatusFilter,
    Charge,
    ChargeState,
    EmailKind,
    ImmortalTier,
    InstallmentStatus,
    OrderId,
    OrderOrigin,
    OrderStatus,
    PaymentMethod,
    PixAutoAuthStatus,
    RefundReason,
    RefundState,
)
from app.domain.whatsapp import (
    WhatsAppMessageCursor,
    WhatsAppMessageId,
    WhatsAppMessageStatus,
    WhatsAppTemplate,
    WhatsAppTriggerType,
)
from app.infra.db.admin import PostgresAdminRepository
from app.infra.db.admin_login import PostgresAdminLoginRepository
from app.infra.db.buyers import PostgresBuyerRepository
from app.infra.db.checkin import PostgresCheckinRepository
from app.infra.db.database import Database
from app.infra.db.guests import PostgresGuestRepository
from app.infra.db.migrator import MIGRATIONS_DIR, migrate
from app.infra.db.mural import PostgresMuralRepository
from app.infra.db.orders import PostgresOrderRepository
from app.infra.db.outbox import PostgresEmailOutbox
from app.infra.db.refunds import PostgresRefundRepository
from app.infra.db.rows import fetch_all
from app.infra.db.whatsapp import PostgresWhatsAppRepository
from app.infra.payments.mock import MockPaymentGateway
from tests.adversarial.support import (
    MailRecorder,
    as_object,
    mail_worker,
    order_id_of,
    order_token_of,
    place_quadro,
    submit,
)
from tests.conftest import build_world
from tests.factories import PaymentEventFactory, quadro_order_with
from tests.postgres import PostgresServer, dump, query

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
    from enum import StrEnum
    from pathlib import Path

    from psycopg.errors import Diagnostic

    from app.domain.models import Catalog, Order, PaymentCapabilities
    from app.infra.db.rows import Connection, Param
    from tests.conftest import World

pytestmark = pytest.mark.anyio

type Schema = psycopg.Connection[DictRow]
type Values = dict[str, Param | Decimal]


# --- Migrações ----------------------------------------------------------------------------------------------------


@pytest.fixture
def blank_url(postgres: PostgresServer) -> Generator[SecretStr]:
    with postgres.new_database(migrated=False) as url:
        yield url


@pytest.fixture
async def blank(blank_url: SecretStr) -> AsyncGenerator[Connection]:
    async with await _connect(blank_url) as connection:
        yield connection


async def _connect(url: SecretStr) -> Connection:
    """Como a conexão que o `Database` abre só para migrar."""
    return await psycopg.AsyncConnection[DictRow].connect(url.get_secret_value(), autocommit=True, row_factory=dict_row)


@asynccontextmanager
async def _opened(url: SecretStr, *, max_size: int = 4) -> AsyncGenerator[Database]:
    database = Database(url, max_size=max_size)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


def _migrations(folder: Path, files: dict[str, str]) -> Path:
    folder.mkdir(exist_ok=True)
    for name, sql in files.items():
        _ = (folder / name).write_text(sql, encoding="utf-8")
    return folder


def _versions(url: SecretStr) -> list[object]:
    return [row["version"] for row in query(url, "SELECT version FROM schema_migrations ORDER BY version")]


def _tables(url: SecretStr) -> set[object]:
    return {row["tablename"] for row in query(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}


def _logged_versions(caplog: pytest.LogCaptureFixture) -> list[object]:
    return [vars(record)["version"] for record in caplog.records if record.message == "migration_applied"]


async def test_an_empty_database_gets_the_whole_schema_only_once(
    blank_url: SecretStr, caplog: pytest.LogCaptureFixture
) -> None:
    history = "SELECT version, applied_at, applied_at > now() - interval '1 minute' AS recent FROM schema_migrations"
    with caplog.at_level(logging.INFO):
        async with _opened(blank_url) as database:
            assert await database.is_ready()
        first = query(blank_url, history)
        async with _opened(blank_url) as database:
            assert await database.is_ready()
    # A segunda abertura não refaz nada: nem a hora em que cada versão entrou muda.
    assert query(blank_url, history) == first
    assert all(row["recent"] for row in first)
    expected = [int(path.name[:4]) for path in sorted(MIGRATIONS_DIR.glob("*.sql"))]
    assert _versions(blank_url) == _logged_versions(caplog) == expected
    assert _tables(blank_url) == {*_family(uuid7()), "schema_migrations"}


@asynccontextmanager
async def _site(
    url: SecretStr, catalog: Catalog, capabilities: PaymentCapabilities
) -> AsyncGenerator[tuple[World, httpx.AsyncClient]]:
    async with _opened(url) as database:
        world = build_world(database, catalog, MockPaymentGateway(capabilities))
        transport = httpx.ASGITransport(app=world.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield world, client


_SUPPORTERS: Final = "SELECT * FROM v_quadro_apoiadores"


async def test_the_quadro_joins_the_old_supporters(
    blank_url: SecretStr, tmp_path: Path, catalog: Catalog, capabilities: PaymentCapabilities
) -> None:
    """A view junta quem já tinha presenteado na lojinha com quem presenteia no dia da festa, e só com quem pagou."""
    files = {file.name: file.read_text(encoding="utf-8") for file in MIGRATIONS_DIR.glob("*.sql")}
    earlier = _migrations(tmp_path / "ate-a-5", {name: sql for name, sql in files.items() if name < "0006"})
    # Fechada antes de o site abrir: a trava do migrador dura enquanto a conexão dele.
    async with await _connect(blank_url) as migrating:
        await migrate(migrating, folder=earlier)
    written, silent, waiting = uuid7(), uuid7(), uuid7()
    changes: dict[UUID, Values] = {
        written: {"paid_at": datetime(2026, 1, 1, tzinfo=UTC)},
        silent: _SILENT | {"paid_at": datetime(2026, 1, 2, tzinfo=UTC)},
        waiting: {"status": "pending", "paid_at": None},
    }
    connect = psycopg.Connection[DictRow].connect
    with connect(blank_url.get_secret_value(), autocommit=True, row_factory=dict_row) as connection:
        for order_id, change in changes.items():
            _insert(connection, "orders", _family(order_id)["orders"] | change)

    async with _site(blank_url, catalog, capabilities) as (world, _):
        old = await world.orders.get(OrderId(written))
        assert old is not None
        assert (old.origin, old.frame_name) == (OrderOrigin.SHOP, None)
        named = await place_quadro(world)
        nameless = await place_quadro(world, quadro_order_with(frame_name="  ", amount="5.00"))
        _ = await place_quadro(world, quadro_order_with(frame_name="Quem não pagou"))
        for order in (named, nameless):
            event = PaymentEventFactory.build(order_id=order.id, value=order.total)
            assert await world.payment_events.handle(event) is OrderStatus.PAID

        found = query(blank_url, _SUPPORTERS)
        assert list(found[0]) == [
            "order_id",
            "origin",
            "payer_name",
            "mural_name",
            "frame_name",
            "nome_sugerido",
            "amount_cents",
            "paid_at",
            "created_at",
        ]
        chosen = ("order_id", "origin", "payer_name", "mural_name", "frame_name", "nome_sugerido", "amount_cents")
        payer = "Maria da Silva"
        assert [tuple(row[column] for column in chosen) for row in found] == [
            (written, "shop", payer, "Tia do Pavê", None, "Tia do Pavê", 32100),
            # Sem recado, o apelido não foi guardado: sobra o nome de quem pagou.
            (silent, "shop", payer, None, None, payer, 32100),
            (named.id, "quadro", payer, None, "Tio Carlos e Tia Ana", "Tio Carlos e Tia Ana", 15000),
            (nameless.id, "quadro", payer, None, None, payer, 500),
        ]

        # Quem pediu para sair continua na conta, sem nome nenhum.
        _ = await world.admin.anonymize(named.id)
        (erased,) = [row for row in query(blank_url, _SUPPORTERS) if row["order_id"] == named.id]
        assert (erased["frame_name"], erased["nome_sugerido"], erased["amount_cents"]) == (None, None, 15000)


async def test_the_site_goes_on_from_a_database_already_in_use(
    database_url: SecretStr, catalog: Catalog, capabilities: PaymentCapabilities
) -> None:
    """A credencial, o mural, a fila de e-mails e o Pix em aberto estão no banco, e não na memória do processo."""
    async with _site(database_url, catalog, capabilities) as (world, client):
        waiting = await submit(client)
        golden = await submit(client, immortal_tier="gold", nickname="Tio", message="Imortal")
        total = Decimal(str(as_object(golden)["total"]))
        event = PaymentEventFactory.build(order_id=order_id_of(golden), value=total)
        assert await world.payment_events.handle(event) is OrderStatus.PAID
    before = dump(database_url)

    async with _site(database_url, catalog, capabilities) as (world, client):
        assert dump(database_url) == before
        order_id = order_id_of(waiting)
        cookie = {"Cookie": f"order_token={order_token_of(waiting)}"}
        assert (await client.get(f"/api/orders/{order_id}", headers=cookie)).status_code == 200
        assert '"nickname":"Tio","message":"Imortal"' in (await client.get("/api/mural")).text
        assert await world.payment_events.handle(PaymentEventFactory.build(order_id=order_id)) is OrderStatus.PAID
        mail = MailRecorder()
        assert await mail_worker(world, mail).process_due() == 2 * len(PAYMENT_EMAILS)
        assert sorted(message.kind for message in mail.sent) == sorted(2 * PAYMENT_EMAILS)


async def test_a_database_that_refuses_the_migration_stops_the_startup(blank_url: SecretStr) -> None:
    """O conflito só aparece no fim da 0001: tudo o que ela já tinha criado precisa sumir junto."""
    _ = query(blank_url, "CREATE TABLE stray (id INTEGER); CREATE INDEX refund_requests_due_idx ON stray (id)")
    database = Database(blank_url)
    with pytest.raises(StorageError, match=r"^migração 1: DuplicateTable 42P07$"):
        await database.open()
    assert not await database.is_ready()
    assert _versions(blank_url) == []
    assert _tables(blank_url) == {"stray", "schema_migrations"}

    _ = query(blank_url, "DROP TABLE stray")
    async with _opened(blank_url) as reopened:
        assert await reopened.is_ready()


@pytest.mark.parametrize(
    "names",
    [
        ("bad.sql",),
        ("0001_UM.sql",),
        ("0001_primeira.sql", "0001_segunda.sql"),
        ("0001_primeira.sql", "0002-segunda.sql"),
    ],
)
async def test_a_wrong_file_name_stops_the_startup(
    blank: Connection, blank_url: SecretStr, tmp_path: Path, names: tuple[str, ...]
) -> None:
    folder = _migrations(tmp_path / "migrations", dict.fromkeys(names, "CREATE TABLE feita (id TEXT);"))
    with pytest.raises(StorageError, match="inválido ou repetido"):
        await migrate(blank, folder=folder)
    # Nem as de nome certo entram.
    assert _versions(blank_url) == []
    assert _tables(blank_url) == {"schema_migrations"}


@pytest.mark.parametrize(
    ("broken", "error"),
    [
        ("SELECT * FROM nowhere;", "UndefinedTable 42P01"),
        ("INSERT INTO guests VALUES ('Maria da Silva', 1);", "UniqueViolation 23505 guests guests_pkey"),
        ("INSERT INTO guests VALUES ('Zenobia Quintaneiro', 0);", "CheckViolation 23514 guests guests_gifts_check"),
        # Estas duas só falham depois de tudo feito: uma no registro da versão, a outra no COMMIT, com a chave adiada.
        (
            "INSERT INTO schema_migrations (version) VALUES (2);",
            "UniqueViolation 23505 schema_migrations schema_migrations_pkey",
        ),
        ("DELETE FROM guests WHERE name = 'Maria da Silva';", "ForeignKeyViolation 23503 messages messages_guest_fkey"),
    ],
)
async def test_a_failed_migration_changes_nothing_and_can_be_fixed(
    blank: Connection, blank_url: SecretStr, tmp_path: Path, caplog: pytest.LogCaptureFixture, broken: str, error: str
) -> None:
    folder = _migrations(
        tmp_path / "migrations",
        {
            "0001_base.sql": "CREATE TABLE guests (name TEXT PRIMARY KEY, gifts INTEGER CHECK (gifts > 0));\n"
            "CREATE TABLE messages (guest TEXT REFERENCES guests (name) DEFERRABLE INITIALLY DEFERRED);\n"
            "INSERT INTO guests VALUES ('Maria da Silva', 1);\nINSERT INTO messages VALUES ('Maria da Silva');\n",
            "0002_broken.sql": f"CREATE TABLE extra (id INTEGER);\nINSERT INTO guests VALUES ('Nestor', 2);\n{broken}",
        },
    )
    with caplog.at_level(logging.INFO), pytest.raises(StorageError) as refused:
        await migrate(blank, folder=folder)
    assert str(refused.value) == f"migração 2: {error}"
    # Nada do que iria para o log diz de quem era a linha, que a mensagem do PostgreSQL repete inteira.
    report = "".join(traceback.format_exception(refused.value))
    assert not [name for name in ("Maria", "Nestor", "Zenobia") if name in report]
    # A primeira ficou; a segunda foi desfeita por inteiro.
    assert _versions(blank_url) == _logged_versions(caplog) == [1]
    assert _tables(blank_url) == {"guests", "messages", "schema_migrations"}
    assert query(blank_url, "SELECT name FROM guests") == [{"name": "Maria da Silva"}]

    _ = _migrations(folder, {"0002_broken.sql": "INSERT INTO guests VALUES ('Nestor', 2);"})
    await migrate(blank, folder=folder)
    assert _versions(blank_url) == [1, 2]
    assert query(blank_url, "SELECT count(*) AS n FROM guests") == [{"n": 2}]


async def test_a_table_in_use_makes_the_migration_give_up(
    blank: Connection, blank_url: SecretStr, tmp_path: Path
) -> None:
    """Esperar travaria o site: atrás do ALTER, toda consulta nova à tabela também entraria na fila."""
    base = "CREATE TABLE gifts AS SELECT current_setting('lock_timeout') AS lock_timeout;"
    folder = _migrations(tmp_path / "migrations", {"0001_base.sql": base})
    await migrate(blank, folder=folder)
    assert query(blank_url, "SELECT * FROM gifts") == [{"lock_timeout": "5s"}]

    # O mesmo limite do migrador, só que menor, para o teste não esperar os 5 s.
    change = "SET LOCAL lock_timeout = '50ms';\nALTER TABLE gifts ADD COLUMN name TEXT;"
    _ = _migrations(folder, {"0002_change.sql": change})
    async with await _connect(blank_url) as reader, reader.transaction():
        _ = await fetch_all(reader, "SELECT * FROM gifts", {})
        with pytest.raises(StorageError, match=r"^migração 2: LockNotAvailable 55P03$"):
            await migrate(blank, folder=folder)
        # A leitura demorada segue aberta, e quem chega depois já não espera por ninguém.
        assert query(blank_url, "SELECT * FROM gifts") == [{"lock_timeout": "5s"}]
    assert _versions(blank_url) == [1]
    await migrate(blank, folder=folder)
    assert _versions(blank_url) == [1, 2]


# --- Restrições ---------------------------------------------------------------------------------------------------

_AT: Final = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
_DAY: Final = _AT.date()
_OTHER: Final = UUID(int=1)
_SILENT: Final[Values] = {"immortal_tier": "none", "nickname": None, "message": None}
_PIX: Final[Values] = {"pix_qr_code": "iVBORw0KGgo=", "pix_copy_paste": "00020126", "pix_expires_at": _AT}
_BOLETO: Final[Values] = {"boleto_line": "0" * 47, "boleto_barcode": "0" * 44, "boleto_due_date": _DAY}
_QUADRO: Final[Values] = _SILENT | {"origin": "quadro", "frame_name": "Tio Carlos e Tia Ana"}
_ERASED: Final[Values] = {
    "anonymized_at": _AT,
    "payer_name": None,
    "payer_email": None,
    "nickname": None,
    "message": None,
    "fingerprint": "",
}


def _invite_code_for(order_id: UUID) -> str:
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    value = order_id.int
    chars: list[str] = []
    for _ in range(8):
        chars.append(alphabet[value % len(alphabet)])
        value //= len(alphabet)
    return "".join(chars)


def _family(order_id: UUID) -> dict[str, Values]:
    """Uma linha válida em cada tabela, todas do mesmo pedido, na ordem em que as chaves deixam gravar."""
    round_id = uuid7()
    family_id = uuid7()
    member_id = uuid7()
    return {
        "event_settings": {
            "id": 1,
            "target_capacity": 150,
            "weight_adult": Decimal("1.00"),
            "weight_child": Decimal("0.50"),
            "weight_baby": Decimal("0.00"),
            "age_label_baby": "Bebê (0 a 5 anos)",
            "age_label_child": "Criança (6 a 10 anos)",
            "age_label_adult": "Adulto (11+ anos)",
            "updated_at": _AT,
        },
        "rsvp_rounds": {
            "id": round_id,
            "name": "Rodada 1",
            "sort_order": 1,
            "is_active": False,
            "created_at": _AT,
        },
        "guest_families": {
            "id": family_id,
            "invite_code": _invite_code_for(order_id),
            "qr_token": f"tok_{order_id.hex}",
            "label": "Família da Silva",
            "list_status": "invited",
            "priority": 2,
            "group_name": "Geral",
            "max_slots": 4,
            "internal_notes": None,
            "promoted_at": None,
            "created_at": _AT,
            "updated_at": _AT,
        },
        "guest_members": {
            "id": member_id,
            "family_id": family_id,
            "full_name": "Maria da Silva",
            "phone": "21999999999",
            "age_bracket": "adult",
            "is_head": True,
            "added_by": "admin",
            "rsvp_status": "confirmed",
            "last_confirmed_round_id": round_id,
            "last_responded_at": _AT,
            "dietary_restrictions": None,
            "whatsapp_opt_out": False,
            "created_at": _AT,
            "updated_at": _AT,
        },
        "whatsapp_messages": {
            "id": uuid7(),
            "family_id": family_id,
            "member_id": member_id,
            "round_id": round_id,
            "created_at": _AT,
            "updated_at": _AT,
            "template_name": "convite_inicial",
            "phone": "21999999999",
            "trigger_type": "manual_campaign",
            "meta_message_id": f"wamid.{order_id.hex}",
            "status": "sent",
            "error_detail": None,
        },
        "checkin_pins": {
            "id": uuid7(),
            "created_at": _AT,
            "expires_at": _AT + timedelta(hours=24),
            "revoked_at": None,
            "pin_hash": f"{order_id.hex}{order_id.hex}",
            "label": "Equipe Recepção",
            "created_by_email": "john@example.com",
        },
        "checkin_events": {
            "event_id": uuid7(),
            "family_id": family_id,
            "member_id": member_id,
            "occurred_at": _AT,
            "synced_at": _AT,
            "action": "check_in",
            "exceptional_name": None,
            "exceptional_notes": None,
            "device_id": "tablet-entrada-1",
            "operator_label": "Equipe Recepção",
        },
        "orders": {
            "id": order_id,
            "idempotency_key": uuid7(),
            "status": "paid",
            "charge_state": "created",
            "method": "pix",
            "installments": 1,
            "immortal_tier": "common",
            "nickname": "Tia do Pavê",
            "message": "Felicidades!",
            "gifts_cents": 32000,
            "immortal_cents": 100,
            "payer_name": "Maria da Silva",
            "payer_email": "maria@example.com",
            "fingerprint": "assinatura",
            "created_at": _AT,
            "paid_at": _AT,
            "privacy_version": "2026-12-28",
            "privacy_accepted_at": _AT,
        },
        "order_lines": {
            "order_id": order_id,
            "position": 0,
            "item_id": "sofa-soneca",
            "item_name": "Sofá da Soneca Lendária",
            "amount_cents": 32000,
            "price_cents": 320000,
        },
        "order_tokens": {"token_hash": uuid7().hex, "order_id": order_id, "created_at": _AT},
        "order_cards": {"order_id": order_id, "position": 1, "amount_cents": 16000, "installments": 1},
        "pix_automatic_plans": {
            "order_id": order_id,
            "first_cents": 16000,
            "installment_cents": 16000,
            "start_date": _DAY,
            "finish_date": _DAY,
            "status": "active",
        },
        "pix_automatic_installments": {
            "order_id": order_id,
            "number": 1,
            "amount_cents": 16000,
            "due_date": _DAY,
            "status": "paid",
        },
        "webhook_events": {"event_id": f"evt_{order_id}", "type": "PAYMENT_CONFIRMED", "received_at": _AT},
        "mural_entries": {"id": uuid7(), "order_id": order_id, "published_at": _AT},
        "email_outbox": {
            "id": uuid7(),
            "order_id": order_id,
            "kind": "guest_receipt",
            "next_attempt_at": _AT,
            "created_at": _AT,
        },
        "refund_requests": {"order_id": order_id, "state": "awaiting_couple", "requested_at": _AT},
        "admin_otp_codes": {
            "id": uuid7(),
            "created_at": _AT,
            "expires_at": _AT + timedelta(minutes=10),
            "email_normalized": "john@example.com",
            "code_hash": uuid7().hex,
        },
        "admin_sessions": {
            "id": uuid7(),
            "created_at": _AT,
            "expires_at": _AT + timedelta(hours=24),
            "token_hash": uuid7().hex,
            "email_normalized": "john@example.com",
            "role": "couple",
        },
        "buyers": {
            "id": uuid7(),
            "linked_family_id": family_id,
            "last_order_at": _AT,
            "created_at": _AT,
            "updated_at": _AT,
            "orders_count": 1,
            "has_paid_order": True,
            "email_normalized": f"maria-{order_id}@example.com",
            "full_name": "Maria da Silva",
            "phone": "21999999999",
            "last_order_status": "paid",
        },
    }


_CHILDREN: Final = tuple(table for table, row in _family(_OTHER).items() if "order_id" in row)

# O que muda na linha válida de cada tabela, e a restrição que tem de barrar a mudança.
_REFUSED: Final[dict[str, tuple[tuple[str, Values], ...]]] = {
    "orders": (
        ("orders_gifts_cents_check", {"gifts_cents": 0}),
        ("orders_immortal_cents_check", {"immortal_cents": -1}),
        ("orders_status_check", {"status": "approved"}),
        ("orders_charge_state_check", {"charge_state": "captured"}),
        ("orders_method_check", {"method": "debit_card"}),
        ("orders_immortal_tier_check", {"immortal_tier": "silver"}),
        # Cada forma de pagamento tem a sua faixa de parcelas.
        ("orders_installments_check", {"method": "credit_card", "installments": 0}),
        ("orders_installments_check", {"method": "credit_card", "installments": 22}),
        ("orders_single_payment_check", {"method": "pix", "installments": 2}),
        ("orders_single_payment_check", {"method": "boleto", "installments": 2}),
        ("orders_single_payment_check", {"method": "two_cards", "installments": 2}),
        ("orders_pix_automatic_check", {"method": "pix_automatic", "installments": 1}),
        ("orders_pix_automatic_check", {"method": "pix_automatic", "installments": 13}),
        # Recado e nível andam juntos.
        ("orders_silent_check", _SILENT | {"message": "Felicidades!"}),
        ("orders_silent_check", _SILENT | {"nickname": "Tia do Pavê"}),
        ("orders_message_check", {"message": None}),
        # Um código pela metade não paga nada.
        ("orders_pix_check", _PIX | {"pix_qr_code": None}),
        ("orders_pix_check", _PIX | {"pix_copy_paste": None}),
        ("orders_pix_check", _PIX | {"pix_expires_at": None}),
        ("orders_pix_check", {"pix_copy_paste": "00020126"}),
        ("orders_boleto_check", _BOLETO | {"boleto_line": None}),
        ("orders_boleto_check", _BOLETO | {"boleto_barcode": None}),
        ("orders_boleto_check", _BOLETO | {"boleto_due_date": None}),
        ("orders_boleto_check", {"boleto_line": "0" * 47}),
        ("orders_privacy_check", {"privacy_version": None}),
        ("orders_privacy_check", {"privacy_accepted_at": None}),
        # O pagador só some na anonimização, e com ele some tudo o que é pessoal.
        ("orders_payer_check", {"payer_name": None}),
        ("orders_payer_check", {"payer_email": None}),
        ("orders_payer_check", _ERASED | {"payer_name": "Maria da Silva"}),
        ("orders_payer_check", _ERASED | {"payer_email": "maria@example.com"}),
        ("orders_anonymized_check", _ERASED | {"nickname": "Tia do Pavê"}),
        ("orders_anonymized_check", _ERASED | {"message": "Felicidades!"}),
        ("orders_anonymized_check", _ERASED | {"fingerprint": "assinatura"}),
        ("orders_anonymized_check", _ERASED | _PIX),
        ("orders_anonymized_check", _ERASED | _BOLETO),
        ("orders_anonymized_check", _QUADRO | _ERASED),
        ("orders_origin_check", _SILENT | {"origin": "mural"}),
        # Um pedido com recado não pode ser do quadro: ele iria para o mural.
        ("orders_quadro_check", {"origin": "quadro"}),
        # O nome do quadro só existe em pedido do quadro, com 1 a 60 caracteres.
        ("orders_frame_name_check", {"frame_name": "Tia Ana"}),
        ("orders_frame_name_check", _QUADRO | {"frame_name": ""}),
        ("orders_frame_name_check", _QUADRO | {"frame_name": "a" * 61}),
    ),
    "order_lines": (
        ("order_lines_amount_cents_check", {"amount_cents": 0}),
        ("order_lines_price_cents_check", {"price_cents": 0}),
        ("order_lines_position_check", {"position": -1}),
    ),
    "order_cards": (
        ("order_cards_amount_cents_check", {"amount_cents": 0}),
        ("order_cards_position_check", {"position": 0}),
        ("order_cards_position_check", {"position": 3}),
        ("order_cards_installments_check", {"installments": 0}),
        ("order_cards_installments_check", {"installments": 22}),
    ),
    "pix_automatic_plans": (
        ("pix_automatic_plans_first_cents_check", {"first_cents": 0}),
        ("pix_automatic_plans_installment_cents_check", {"installment_cents": 0}),
        ("pix_automatic_plans_status_check", {"status": "paused"}),
        ("pix_automatic_plans_dates_check", {"start_date": _DAY + timedelta(days=1)}),
    ),
    "pix_automatic_installments": (
        ("pix_automatic_installments_amount_cents_check", {"amount_cents": 0}),
        ("pix_automatic_installments_attempts_check", {"attempts": -1}),
        ("pix_automatic_installments_number_check", {"number": 0}),
        ("pix_automatic_installments_number_check", {"number": 13}),
        ("pix_automatic_installments_status_check", {"status": "late"}),
    ),
    "email_outbox": (
        ("email_outbox_attempts_check", {"attempts": -1}),
        ("email_outbox_kind_check", {"kind": "newsletter"}),
        ("email_outbox_status_check", {"status": "lost"}),
    ),
    "refund_requests": (
        ("refund_requests_attempts_check", {"attempts": -1}),
        ("refund_requests_state_check", {"state": "done"}),
        ("refund_requests_reason_check", {"reason": "regret"}),
        ("refund_requests_closed_check", {"state": "closed"}),
        ("refund_requests_closed_check", {"closed_at": _AT}),
        # Só o que está com o site ou com o gateway tem hora para a próxima tentativa.
        ("refund_requests_queue_check", {"state": "queued"}),
        ("refund_requests_queue_check", {"state": "requested"}),
        ("refund_requests_queue_check", {"next_attempt_at": _AT}),
    ),
    "admin_otp_codes": (
        ("admin_otp_codes_attempts_check", {"attempts": -1}),
        ("admin_otp_codes_email_normalized_check", {"email_normalized": "John@example.com"}),
    ),
    "admin_sessions": (
        ("admin_sessions_email_normalized_check", {"email_normalized": "John@example.com"}),
        ("admin_sessions_role_check", {"role": "admin"}),
    ),
    "buyers": (
        ("buyers_orders_count_check", {"orders_count": 0}),
        ("buyers_email_normalized_check", {"email_normalized": "Maria@example.com"}),
        ("buyers_full_name_check", {"full_name": ""}),
        ("buyers_full_name_check", {"full_name": "a" * 101}),
        ("buyers_phone_check", {"phone": "123"}),
        ("buyers_phone_check", {"phone": "2199999999a"}),
        ("buyers_last_order_status_check", {"last_order_status": "approved"}),
    ),
    "event_settings": (
        ("event_settings_id_check", {"id": 2}),
        ("event_settings_target_capacity_check", {"target_capacity": 0}),
        ("event_settings_weight_adult_check", {"weight_adult": Decimal("-0.10")}),
        ("event_settings_weight_child_check", {"weight_child": Decimal("2.50")}),
        ("event_settings_weight_baby_check", {"weight_baby": Decimal("-0.01")}),
        ("event_settings_age_label_baby_check", {"age_label_baby": ""}),
        ("event_settings_age_label_child_check", {"age_label_child": "a" * 81}),
        ("event_settings_age_label_adult_check", {"age_label_adult": ""}),
    ),
    "rsvp_rounds": (
        ("rsvp_rounds_sort_order_check", {"sort_order": 0}),
        ("rsvp_rounds_name_check", {"name": ""}),
    ),
    "guest_families": (
        ("guest_families_max_slots_check", {"max_slots": 0}),
        ("guest_families_priority_check", {"priority": 5}),
        ("guest_families_invite_code_check", {"invite_code": "INVALID0"}),
        ("guest_families_qr_token_check", {"qr_token": "curto"}),
        ("guest_families_label_check", {"label": ""}),
        ("guest_families_list_status_check", {"list_status": "vip"}),
        ("guest_families_group_name_check", {"group_name": ""}),
        ("guest_families_internal_notes_check", {"internal_notes": "a" * 1001}),
    ),
    "guest_members": (
        ("guest_members_full_name_check", {"full_name": ""}),
        ("guest_members_phone_check", {"age_bracket": "child", "phone": "123"}),
        ("guest_members_age_bracket_check", {"age_bracket": "teen"}),
        ("guest_members_added_by_check", {"added_by": "guest"}),
        ("guest_members_rsvp_status_check", {"rsvp_status": "maybe"}),
        ("guest_members_dietary_restrictions_check", {"dietary_restrictions": "a" * 301}),
        ("guest_members_adult_phone_check", {"age_bracket": "adult", "phone": None}),
    ),
    "whatsapp_messages": (
        ("whatsapp_messages_template_name_check", {"template_name": "desconhecido"}),
        ("whatsapp_messages_phone_check", {"phone": "123"}),
        ("whatsapp_messages_trigger_type_check", {"trigger_type": "broadcast"}),
        ("whatsapp_messages_meta_message_id_check", {"meta_message_id": ""}),
        ("whatsapp_messages_status_check", {"status": "deleted"}),
        ("whatsapp_messages_error_detail_check", {"error_detail": "a" * 501}),
    ),
    "checkin_pins": (
        ("checkin_pins_pin_hash_check", {"pin_hash": "curto"}),
        ("checkin_pins_label_check", {"label": ""}),
        ("checkin_pins_created_by_email_check", {"created_by_email": "John@example.com"}),
        ("checkin_pins_check", {"expires_at": _AT}),
    ),
    "checkin_events": (
        ("checkin_events_action_check", {"action": "arrived"}),
        ("checkin_events_exceptional_name_check", {"action": "exceptional_entry", "exceptional_name": ""}),
        ("checkin_events_exceptional_notes_check", {"exceptional_notes": "a" * 301}),
        ("checkin_events_device_id_check", {"device_id": ""}),
        ("checkin_events_operator_label_check", {"operator_label": ""}),
        ("checkin_events_exceptional_check", {"action": "exceptional_entry", "exceptional_name": None}),
        ("checkin_events_exceptional_check", {"action": "check_in", "exceptional_name": "Convidado Extra"}),
    ),
}

# O que muda na segunda gravação da mesma linha. O que continua igual é o que não pode se repetir.
_REPEATED: Final[tuple[tuple[str, str, Values], ...]] = (
    ("event_settings", "event_settings_pkey", {}),
    ("rsvp_rounds", "rsvp_rounds_pkey", {}),
    ("guest_families", "guest_families_pkey", {"invite_code": "ABCDEFGH", "qr_token": "tok_" + "f" * 32}),
    ("guest_families", "guest_families_invite_code_key", {"id": _OTHER, "qr_token": "tok_" + "e" * 32}),
    ("guest_families", "guest_families_qr_token_key", {"id": _OTHER, "invite_code": "ABCDEFGJ"}),
    ("guest_members", "guest_members_pkey", {"is_head": False}),
    ("guest_members", "guest_members_one_head_per_family_key", {"id": _OTHER, "is_head": True}),
    ("whatsapp_messages", "whatsapp_messages_pkey", {"meta_message_id": "wamid.outro"}),
    ("whatsapp_messages", "whatsapp_messages_meta_message_id_key", {"id": _OTHER}),
    ("checkin_pins", "checkin_pins_pkey", {"pin_hash": "b" * 64}),
    ("checkin_pins", "checkin_pins_pin_hash_key", {"id": _OTHER}),
    ("checkin_events", "checkin_events_pkey", {}),
    ("orders", "orders_pkey", {"idempotency_key": _OTHER}),
    ("orders", "orders_idempotency_key_key", {"id": _OTHER}),
    ("order_lines", "order_lines_pkey", {"item_id": "air-fryer"}),
    ("order_lines", "order_lines_order_id_item_id_key", {"position": 1}),
    ("order_tokens", "order_tokens_pkey", {}),
    ("order_cards", "order_cards_pkey", {}),
    ("pix_automatic_plans", "pix_automatic_plans_pkey", {}),
    ("pix_automatic_installments", "pix_automatic_installments_pkey", {}),
    ("webhook_events", "webhook_events_pkey", {}),
    ("mural_entries", "mural_entries_pkey", {"order_id": _OTHER}),
    ("mural_entries", "mural_entries_order_id_key", {"id": _OTHER}),
    ("email_outbox", "email_outbox_pkey", {"kind": "couple_alert"}),
    ("email_outbox", "email_outbox_order_id_kind_key", {"id": _OTHER}),
    ("refund_requests", "refund_requests_pkey", {}),
    ("admin_otp_codes", "admin_otp_codes_pkey", {}),
    ("admin_sessions", "admin_sessions_pkey", {"token_hash": "outro-hash"}),
    ("admin_sessions", "admin_sessions_token_hash_key", {"id": _OTHER}),
    ("buyers", "buyers_pkey", {"email_normalized": "outro@example.com"}),
    ("buyers", "buyers_email_normalized_key", {"id": _OTHER}),
)


@pytest.fixture(scope="module")
def schema_connection(postgres: PostgresServer) -> Generator[Schema]:
    with postgres.new_database() as url:
        connect = psycopg.Connection[DictRow].connect
        with connect(url.get_secret_value(), autocommit=True, row_factory=dict_row) as connection:
            yield connection


@pytest.fixture
def schema(schema_connection: Schema) -> Generator[Schema]:
    """O esquema sem nenhuma linha. O que cada teste muda é desfeito no fim dele."""
    with schema_connection.transaction(force_rollback=True):
        _ = schema_connection.execute("DELETE FROM event_settings; DELETE FROM rsvp_rounds;")
        yield schema_connection


def _insert(schema: Schema, table: str, row: Values) -> None:
    columns, values = SQL(", ").join(map(Identifier, row)), SQL(", ").join(map(Placeholder, row))
    _ = schema.execute(SQL("INSERT INTO {} ({}) VALUES ({})").format(Identifier(table), columns, values), row)


def _insert_all(schema: Schema, rows: dict[str, Values]) -> None:
    for table, row in rows.items():
        if table == "event_settings":
            columns, values = SQL(", ").join(map(Identifier, row)), SQL(", ").join(map(Placeholder, row))
            _ = schema.execute(
                SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (id) DO NOTHING").format(
                    Identifier(table), columns, values
                ),
                row,
            )
            continue
        _insert(schema, table, row)


@pytest.mark.parametrize(
    ("table", "constraint", "changes"),
    [(table, constraint, changes) for table, cases in _REFUSED.items() for constraint, changes in cases],
)
def test_the_schema_refuses_each_contradiction(schema: Schema, table: str, constraint: str, changes: Values) -> None:
    with pytest.raises(psycopg.errors.CheckViolation) as refused:
        _insert(schema, table, _family(uuid7())[table] | changes)
    assert refused.value.diag.constraint_name == constraint


@pytest.mark.parametrize(("table", "constraint", "changes"), _REPEATED)
def test_the_schema_refuses_what_must_be_unique(schema: Schema, table: str, constraint: str, changes: Values) -> None:
    family = _family(uuid7())
    _insert_all(schema, family)
    with pytest.raises(psycopg.errors.UniqueViolation) as refused:
        _insert(schema, table, family[table] | changes)
    assert refused.value.diag.constraint_name == constraint


@pytest.mark.parametrize("table", _CHILDREN)
def test_the_schema_refuses_a_row_without_its_order(schema: Schema, table: str) -> None:
    with pytest.raises(psycopg.errors.ForeignKeyViolation) as refused:
        _insert(schema, table, _family(uuid7())[table])
    assert refused.value.diag.constraint_name == f"{table}_order_id_fkey"


_EXTRA_FKS: Final[tuple[tuple[str, str, Values], ...]] = (
    ("guest_members", "guest_members_family_id_fkey", {"last_confirmed_round_id": None}),
    ("guest_members", "guest_members_last_confirmed_round_id_fkey", {"last_confirmed_round_id": _OTHER}),
    ("buyers", "buyers_linked_family_id_fkey", {"linked_family_id": _OTHER}),
    ("whatsapp_messages", "whatsapp_messages_family_id_fkey", {"round_id": None}),
    ("whatsapp_messages", "whatsapp_messages_member_id_fkey", {"member_id": _OTHER, "round_id": None}),
    ("whatsapp_messages", "whatsapp_messages_round_id_fkey", {"round_id": _OTHER}),
    ("checkin_events", "checkin_events_family_id_fkey", {"member_id": None}),
    ("checkin_events", "checkin_events_member_id_fkey", {"family_id": None}),
)


@pytest.mark.parametrize(("table", "constraint", "changes"), _EXTRA_FKS)
def test_the_schema_refuses_orphan_guest_references(
    schema: Schema, table: str, constraint: str, changes: Values
) -> None:
    family = _family(uuid7())
    if constraint in {
        "guest_members_last_confirmed_round_id_fkey",
        "whatsapp_messages_member_id_fkey",
        "whatsapp_messages_round_id_fkey",
    }:
        _insert(schema, "guest_families", family["guest_families"])
    if constraint == "whatsapp_messages_round_id_fkey":
        _insert(schema, "guest_members", family["guest_members"] | {"last_confirmed_round_id": None})
    with pytest.raises(psycopg.errors.ForeignKeyViolation) as refused:
        _insert(schema, table, family[table] | changes)
    assert refused.value.diag.constraint_name == constraint


def test_only_one_rsvp_round_can_be_active(schema: Schema) -> None:
    first = _family(uuid7())["rsvp_rounds"] | {"is_active": True}
    second = first | {"id": uuid7(), "sort_order": 2}
    _insert(schema, "rsvp_rounds", first)
    with pytest.raises(psycopg.errors.UniqueViolation) as refused:
        _insert(schema, "rsvp_rounds", second)
    assert refused.value.diag.constraint_name == "rsvp_rounds_one_active_key"


def test_every_constraint_has_a_case_above(schema: Schema) -> None:
    # O PostgreSQL também guarda ali cada NOT NULL, que é o tipo "n".
    found = schema.execute(
        "SELECT conname FROM pg_constraint WHERE connamespace = 'public'::regnamespace AND contype <> 'n'"
    )
    tested = {
        *(constraint for cases in _REFUSED.values() for constraint, _ in cases),
        *(constraint for _, constraint, _ in _REPEATED),
        *(f"{table}_order_id_fkey" for table in _CHILDREN),
        *(constraint for _, constraint, _ in _EXTRA_FKS),
    }
    # Índices parciais únicos (`_one_head_per_family_key`) não entram em pg_constraint.
    expected = tested - {"guest_members_one_head_per_family_key"}
    assert {row["conname"] for row in found} == expected | {"schema_migrations_pkey"}


@pytest.mark.parametrize(
    ("table", "changes"),
    [
        ("orders", {"nickname": None}),
        ("orders", _SILENT),
        ("orders", _PIX),
        ("orders", _BOLETO | {"method": "boleto"}),
        ("orders", _ERASED),
        ("orders", _ERASED | {"immortal_tier": "none"}),
        ("orders", _QUADRO | {"frame_name": "ã" * 60}),
        ("orders", _QUADRO | {"frame_name": None}),
        ("orders", _QUADRO | _ERASED | {"frame_name": None}),
        ("orders", {"privacy_version": None, "privacy_accepted_at": None}),
        ("orders", {"method": "credit_card", "installments": 21}),
        ("orders", {"method": "pix_automatic", "installments": 2}),
        ("orders", {"method": "pix_automatic", "installments": 12}),
        ("order_cards", {"position": 2, "installments": 21}),
        ("pix_automatic_installments", {"number": 12}),
        ("refund_requests", {"state": "queued", "next_attempt_at": _AT}),
        ("refund_requests", {"state": "requested", "next_attempt_at": _AT}),
        ("refund_requests", {"state": "closed", "closed_at": _AT}),
    ],
)
def test_the_schema_accepts_what_the_site_writes(schema: Schema, table: str, changes: Values) -> None:
    family = _family(uuid7())
    _insert_all(schema, family | {table: family[table] | changes})


@pytest.mark.parametrize(
    ("constraint", "known"),
    [
        ("orders_status_check", OrderStatus),
        ("orders_charge_state_check", ChargeState),
        ("orders_method_check", PaymentMethod),
        ("orders_immortal_tier_check", ImmortalTier),
        ("orders_origin_check", OrderOrigin),
        ("pix_automatic_plans_status_check", PixAutoAuthStatus),
        ("pix_automatic_installments_status_check", InstallmentStatus),
        ("email_outbox_kind_check", EmailKind),
        ("refund_requests_state_check", RefundState),
        ("refund_requests_reason_check", RefundReason),
        ("admin_sessions_role_check", AdminRole),
        ("buyers_last_order_status_check", OrderStatus),
        ("guest_families_list_status_check", GuestListStatus),
        ("guest_members_age_bracket_check", AgeBracket),
        ("guest_members_added_by_check", AddedBy),
        ("guest_members_rsvp_status_check", RsvpStatus),
        ("whatsapp_messages_template_name_check", WhatsAppTemplate),
        ("whatsapp_messages_trigger_type_check", WhatsAppTriggerType),
        ("whatsapp_messages_status_check", WhatsAppMessageStatus),
        ("checkin_events_action_check", CheckinAction),
    ],
)
def test_the_schema_and_the_domain_know_the_same_values(schema: Schema, constraint: str, known: type[StrEnum]) -> None:
    """Um valor novo só no código faria o banco recusar o pedido inteiro na primeira vez em que aparecesse."""
    found = schema.execute(
        r"SELECT quoted[1] AS value FROM pg_constraint, regexp_matches(pg_get_constraintdef(oid), $$'(\w+)'$$, 'g') "
        "AS quoted WHERE conname = %s",
        [constraint],
    )
    # Códigos OTP expiram em 10 minutos e saem fora da fila de reenvio (`email_outbox`).
    expected = {*known} - ({EmailKind.ADMIN_LOGIN_CODE} if known is EmailKind else set())
    assert {row["value"] for row in found} == expected


def test_an_order_leaves_with_everything_that_is_its_own(schema: Schema) -> None:
    gone, kept = uuid7(), uuid7()
    for order_id in (gone, kept):
        _insert_all(schema, _family(order_id))
    _ = schema.execute("DELETE FROM orders WHERE id = %s", [gone])
    owners = {
        table: [row["order_id"] for row in schema.execute(SQL("SELECT order_id FROM {}").format(Identifier(table)))]
        for table in _CHILDREN
    }
    assert owners == {table: [kept] for table in _CHILDREN}


# --- Índices ------------------------------------------------------------------------------------------------------

# As chaves estrangeiras sem um índice, válido e da tabela inteira, que comece pelas colunas delas.
_UNINDEXED: Final = """
    SELECT con.conname FROM pg_constraint AS con
    WHERE con.contype = 'f' AND NOT EXISTS (
        SELECT 1 FROM pg_index AS ind
        JOIN pg_class AS index_class ON index_class.oid = ind.indexrelid
        JOIN pg_am AS method ON method.oid = index_class.relam
        WHERE ind.indrelid = con.conrelid AND ind.indisvalid AND ind.indpred IS NULL AND method.amname = 'btree'
            AND ind.indnkeyatts >= cardinality(con.conkey)
            AND (ind.indkey::smallint[])[0:cardinality(con.conkey) - 1] @> con.conkey
    )
"""


def test_every_foreign_key_has_an_index(schema: Schema) -> None:
    """Sem ele, apagar um pedido leria a tabela filha inteira."""
    assert schema.execute(_UNINDEXED).fetchall() == []
    # A consulta acusa mesmo quando falta um.
    _ = schema.execute("DROP INDEX order_tokens_order_id_created_at_idx")
    assert schema.execute(_UNINDEXED).fetchall() == [{"conname": "order_tokens_order_id_fkey"}]


# Cinco meses e meio de site, com um pedido a cada 40 minutos. O pedido n tem o id n e os códigos pay_n, ins_n, aut_n,
# con_n e cus_n. Quase todos estão pagos: só alguns do último dia ainda esperam, e dos que venceram há mais de 30 dias
# sobram os da próxima faxina.
_MONTHS_OF_ORDERS: Final = """
    CREATE TEMP TABLE seeds AS
    SELECT n, lpad(to_hex(n), 32, '0')::uuid AS id, now() - (6000 - n) * interval '40 minutes' AS at,
        (ARRAY['pix', 'pix', 'pix', 'pix', 'credit_card', 'credit_card', 'boleto', 'two_cards', 'pix_automatic']
        )[n % 9 + 1] AS method,
        (ARRAY['none', 'none', 'none', 'common', 'common', 'common', 'common', 'common', 'gold', 'legendary']
        )[n % 10 + 1] AS tier,
        CASE WHEN n > 5960 AND n % 2 = 0 THEN 'pending' WHEN n > 4850 AND n % 7 = 0 THEN 'expired'
            WHEN n % 50 = 1 THEN 'refunded' ELSE 'paid' END AS status
    FROM generate_series(1, 6000) AS n;

    INSERT INTO orders (id, idempotency_key, gifts_cents, immortal_cents, created_at, paid_at, installments, status,
        charge_state, method, immortal_tier, nickname, message, payer_name, payer_email, gateway_payment_id,
        gateway_installment_id, fingerprint)
    SELECT id, lpad(to_hex(n + 1000000), 32, '0')::uuid, 32000, CASE tier WHEN 'none' THEN 0 ELSE 100 END, at,
        CASE WHEN status IN ('paid', 'refunded') THEN at END, CASE method WHEN 'pix_automatic' THEN 6 ELSE 1 END,
        status, CASE WHEN status = 'pending' AND n % 5 = 0 THEN 'ambiguous' ELSE 'created' END, method, tier,
        CASE WHEN tier <> 'none' THEN 'Convidado ' || n END,
        CASE WHEN tier <> 'none' THEN repeat('Felicidades! ', 1 + n % 20) END, 'Convidado da Silva ' || n,
        'convidado' || n || '@example.com', 'pay_' || n, CASE method WHEN 'credit_card' THEN 'ins_' || n END,
        encode(sha256(n::text::bytea), 'hex')
    FROM seeds;
    INSERT INTO order_lines (order_id, amount_cents, price_cents, position, item_id, item_name)
    SELECT id, 16000, 320000, position, 'item-' || position, 'Sofá da Soneca Lendária'
    FROM seeds CROSS JOIN LATERAL generate_series(0, n % 3) AS position;
    INSERT INTO order_tokens (order_id, created_at, token_hash)
    SELECT id, at, encode(sha256(id::text::bytea), 'hex') FROM seeds;
    INSERT INTO order_cards (order_id, amount_cents, position, installments)
    SELECT id, 16000, position, 1 FROM seeds CROSS JOIN generate_series(1, 2) AS position WHERE method = 'two_cards';
    INSERT INTO pix_automatic_plans (order_id, first_cents, installment_cents, start_date, finish_date, status,
        authorization_id, conciliation_id, customer_id)
    SELECT id, 16000, 16000, at, at + interval '150 days', CASE status WHEN 'paid' THEN 'active' ELSE 'cancelled' END,
        'aut_' || n, 'con_' || n, 'cus_' || n FROM seeds WHERE method = 'pix_automatic';
    INSERT INTO pix_automatic_installments (order_id, amount_cents, due_date, number, status, payment_id)
    SELECT id, 16000, due, number,
        CASE WHEN status <> 'paid' THEN 'cancelled' WHEN due < now() THEN 'paid' ELSE 'scheduled' END,
        CASE WHEN status = 'paid' AND due < now() THEN 'pay_' || n || '_' || number END
    FROM seeds CROSS JOIN generate_series(1, 6) AS number
        CROSS JOIN LATERAL (SELECT at + (number - 1) * interval '30 days' AS due) AS calendar
    WHERE method = 'pix_automatic';
    INSERT INTO mural_entries (id, order_id, published_at, hidden)
    SELECT id, id, at, n % 100 = 5 FROM seeds WHERE status = 'paid' AND tier <> 'none';
    INSERT INTO email_outbox (id, order_id, next_attempt_at, created_at, kind, status)
    SELECT uuidv7(), id, at, at, kind, CASE WHEN n > 5990 THEN 'pending' ELSE 'sent' END
    FROM seeds CROSS JOIN (VALUES ('couple_alert'), ('guest_receipt'), ('boleto_issued')) AS kinds (kind)
    WHERE CASE kind WHEN 'boleto_issued' THEN method = 'boleto' ELSE status = 'paid' END;
    INSERT INTO refund_requests (order_id, requested_at, next_attempt_at, state)
    SELECT id, at, at, CASE status WHEN 'paid' THEN 'queued' ELSE 'requested' END FROM seeds
    WHERE status = 'refunded' OR (status = 'paid' AND n % 500 = 0);
    INSERT INTO buyers (id, last_order_at, created_at, updated_at, orders_count, has_paid_order,
        email_normalized, full_name, phone, last_order_status)
    SELECT id, at, at, at, 1, status = 'paid', 'convidado' || n || '@example.com', 'Convidado da Silva ' || n,
        '219' || lpad(n::text, 8, '0'), status
    FROM seeds;
    INSERT INTO admin_otp_codes (id, created_at, expires_at, email_normalized, code_hash)
    SELECT id, at, at + interval '10 minutes', 'admin' || (n % 20) || '@example.com',
        encode(sha256(id::text::bytea), 'hex')
    FROM seeds;
    INSERT INTO admin_sessions (id, created_at, expires_at, token_hash, email_normalized, role)
    SELECT id, at, at + interval '1 day', encode(sha256(id::text::bytea), 'hex'),
        'admin' || (n % 20) || '@example.com', CASE WHEN n % 2 = 0 THEN 'couple' ELSE 'planner' END
    FROM seeds;
    INSERT INTO rsvp_rounds (id, sort_order, is_active, name, created_at)
    SELECT id, n + 1, FALSE, 'Rodada ' || n, at FROM seeds WHERE n <= 20;
    INSERT INTO guest_families (id, invite_code, qr_token, label, list_status, priority, group_name, max_slots,
        created_at, updated_at)
    SELECT id,
        translate(upper(lpad(to_hex(n), 8, '0')), '0123456789ABCDEF', '23456789ABCDEFGH'),
        encode(sha256(('qr_' || n)::bytea), 'hex'),
        'Família ' || n,
        CASE WHEN n % 50 = 0 THEN 'waitlist' ELSE 'invited' END,
        ((n % 4) + 1)::smallint,
        'Grupo ' || (n % 5),
        4,
        at, at
    FROM seeds;
    INSERT INTO guest_members (id, family_id, full_name, phone, age_bracket, is_head, added_by, rsvp_status,
        last_confirmed_round_id, created_at, updated_at)
    SELECT id, id, 'Convidado ' || n, '219' || lpad(n::text, 8, '0'), 'adult', TRUE, 'admin', 'confirmed',
        CASE WHEN n <= 20 THEN id ELSE '01980000-0000-7000-8000-000000000001'::uuid END,
        at, at
    FROM seeds;
    INSERT INTO whatsapp_messages (id, family_id, member_id, round_id, created_at, updated_at, template_name, phone,
        trigger_type, meta_message_id, status)
    SELECT id, id, id,
        CASE WHEN n <= 20 THEN id ELSE '01980000-0000-7000-8000-000000000001'::uuid END,
        at, at, 'convite_inicial', '219' || lpad(n::text, 8, '0'), 'manual_campaign', 'wamid.seed.' || n, 'sent'
    FROM seeds;
    INSERT INTO checkin_pins (id, created_at, expires_at, pin_hash, label, created_by_email)
    SELECT id, at, at + interval '1 day', encode(sha256(('pin_' || n)::bytea), 'hex'), 'Recepção ' || n,
        'admin@example.com'
    FROM seeds;
    INSERT INTO checkin_events (event_id, family_id, member_id, occurred_at, synced_at, action, device_id,
        operator_label)
    SELECT id, id, id, at, at, 'check_in', 'tablet-' || (n % 5), 'Recepção'
    FROM seeds;
    UPDATE buyers SET linked_family_id = id WHERE id IN (SELECT id FROM seeds WHERE n <= 100);
"""
# O auto_explain manda para o cliente o plano de tudo o que a conexão executa, até do que uma chave estrangeira apaga.
# Assim o plano é o da consulta que o repositório fez, e não o de uma cópia dela. Só um superusuário pode ligá-lo.
_EXPLAIN: Final = (
    "-c session_preload_libraries=auto_explain -c auto_explain.log_min_duration=0 -c auto_explain.log_format=json "
    "-c auto_explain.log_level=notice -c auto_explain.log_nested_statements=on -c auto_explain.log_analyze=on"
)


class _Step(BaseModel):
    kind: Annotated[str, Field(alias="Node Type")]
    table: Annotated[str, Field(alias="Relation Name")] = ""
    index: Annotated[str, Field(alias="Index Name")] = ""
    kept: Annotated[float, Field(alias="Actual Rows")]
    dropped: Annotated[float, Field(alias="Rows Removed by Filter")] = 0
    loops: Annotated[float, Field(alias="Actual Loops")]
    steps: Annotated[tuple[_Step, ...], Field(alias="Plans")] = ()

    @property
    def rows_read(self) -> float:
        return (self.kept + self.dropped) * self.loops

    def walk(self) -> Generator[_Step]:
        yield self
        for step in self.steps:
            yield from step.walk()


class _Plan(BaseModel):
    root: Annotated[_Step, Field(alias="Plan")]


@asynccontextmanager
async def _explained(url: SecretStr) -> AsyncGenerator[tuple[Database, Callable[[], list[_Step]]]]:
    """O banco e uma função que devolve os passos de tudo o que rodou desde a última chamada dela."""
    notices: list[str] = []

    def keep(notice: Diagnostic) -> None:
        notices.append(notice.message_primary or "")

    def take_steps() -> list[_Step]:
        plans = [_Plan.model_validate_json(notice.partition("plan:\n")[2]) for notice in notices]
        notices.clear()
        return [step for plan in plans for step in plan.root.walk()]

    # Com uma conexão só, todas as consultas passam pela que tem o ouvinte.
    async with _opened(SecretStr(make_conninfo(url.get_secret_value(), options=_EXPLAIN)), max_size=1) as database:
        async with database.connection() as connection:
            connection.add_notice_handler(keep)
        yield database, take_steps


def _order(number: int) -> OrderId:
    return OrderId(UUID(int=number))


async def _find(orders: PostgresOrderRepository, **codes: str) -> Order | None:
    async with orders.payment_event_transaction() as transaction:
        return await transaction.find_order(PaymentEventFactory.build(order_id=None).model_copy(update=codes))


async def _issue_boleto(orders: PostgresOrderRepository, order_id: OrderId) -> bool:
    boleto = Boleto(digitable_line="0" * 47, barcode="0" * 44, due_date=datetime.now(UTC).date())
    await orders.save_charge(order_id, Charge(payment_id="pay_novo", boleto=boleto))
    return True


async def _forget_old(
    login_repo: PostgresAdminLoginRepository, *, codes_before: datetime, sessions_before: datetime
) -> bool:
    await login_repo.forget_old(codes_before=codes_before, sessions_before=sessions_before)
    return True


async def _delete_round(database: Database, round_id: UUID) -> bool:
    async with database.transaction() as connection:
        _ = await connection.execute("DELETE FROM rsvp_rounds WHERE id = %(id)s", {"id": round_id})
    return True


def _busy_queries(database: Database) -> tuple[tuple[str, Callable[[], Awaitable[object]]], ...]:
    """O que roda a cada visita, a cada aviso de pagamento e a cada ronda, e o índice que atende cada consulta."""
    now = datetime.now(UTC)
    orders = PostgresOrderRepository(database, boleto_emails_per_day=30)
    mural = PostgresMuralRepository(database)
    admin = PostgresAdminRepository(database)
    buyers = PostgresBuyerRepository(database)
    guests = PostgresGuestRepository(database)
    whatsapp = PostgresWhatsAppRepository(database)
    checkin = PostgresCheckinRepository(database)
    login_repo = PostgresAdminLoginRepository(database)
    due_soon = {"due_on_or_before": (now + timedelta(days=8)).date(), "now": now}
    old_cutoff = now - timedelta(days=165)
    buyer_cursor = BuyerCursor(last_order_at=now - timedelta(days=80), id=BuyerId(UUID(int=3000)))
    wa_cursor = WhatsAppMessageCursor(created_at=now - timedelta(days=80), id=WhatsAppMessageId(UUID(int=3000)))
    return (
        ("orders_pkey", partial(orders.get, _order(3005))),
        ("orders_idempotency_key_key", partial(orders.get_by_key, _order(1_003_000))),
        ("order_tokens_order_id_created_at_idx", partial(orders.token_hashes, _order(3000))),
        ("orders_gateway_payment_id_idx", partial(_find, orders, payment_id="pay_3000")),
        ("orders_gateway_installment_id_idx", partial(_find, orders, installment_id="ins_3002")),
        ("pix_automatic_installments_payment_id_idx", partial(_find, orders, payment_id="pay_3005_1")),
        ("pix_automatic_plans_authorization_id_idx", partial(_find, orders, authorization_id="aut_3005")),
        ("pix_automatic_plans_conciliation_id_idx", partial(_find, orders, conciliation_id="con_3005")),
        ("pix_automatic_plans_customer_id_idx", partial(_find, orders, customer_id="cus_3005")),
        ("email_outbox_boleto_created_at_idx", partial(_issue_boleto, orders, _order(5982))),
        ("orders_pending_created_at_idx", partial(orders.reserved_orders, limit=20)),
        (
            "orders_pending_created_at_idx",
            partial(orders.unconfirmed_orders, attempted_before=now - timedelta(hours=1), limit=50),
        ),
        (
            "orders_unpaid_created_at_idx",
            partial(orders.delete_unpaid, created_before=now - timedelta(days=30), limit=500),
        ),
        (
            "pix_automatic_installments_open_due_date_idx",
            partial(orders.due_pix_automatic_installments, **due_soon, limit=20),
        ),
        ("email_outbox_due_idx", partial(PostgresEmailOutbox(database).due_emails, now=now, limit=20)),
        ("refund_requests_due_idx", partial(PostgresRefundRepository(database).due, now=now, limit=20)),
        ("mural_entries_pkey", partial(mural.common_entries, before=None, limit=21)),
        ("mural_entries_pkey", partial(mural.common_entries, before=_order(3000), limit=21)),
        ("mural_entries_pkey", partial(mural.admin_entries, before=_order(3000), limit=51)),
        ("orders_pkey", partial(admin.list_orders, before=None, limit=51)),
        ("orders_pkey", partial(admin.list_orders, before=_order(3000), limit=51)),
        ("orders_payer_email_idx", partial(admin.anonymize_order, _order(3001), at=now)),
        ("buyers_last_order_at_idx", partial(buyers.list_buyers, before=None, limit=51, query=None, status=None)),
        (
            "buyers_last_order_at_idx",
            partial(buyers.list_buyers, before=buyer_cursor, limit=51, query=None, status=None),
        ),
        (
            "buyers_last_order_at_idx",
            partial(buyers.list_buyers, before=None, limit=51, query=None, status=BuyerStatusFilter.PAID),
        ),
        (
            "buyers_paid_last_order_at_idx",
            partial(buyers.list_buyers, before=None, limit=51, query=None, status=BuyerStatusFilter.UNPAID),
        ),
        (
            "admin_otp_codes_email_created_at_idx",
            partial(
                login_repo.recent_activity,
                "admin1@example.com",
                codes_since=now - timedelta(minutes=10),
                failures_since=now - timedelta(days=1),
            ),
        ),
        (
            "admin_otp_codes_created_at_idx",
            partial(_forget_old, login_repo, codes_before=old_cutoff, sessions_before=old_cutoff),
        ),
        (
            "admin_sessions_expires_at_idx",
            partial(_forget_old, login_repo, codes_before=old_cutoff, sessions_before=old_cutoff + timedelta(days=2)),
        ),
        (
            "guest_families_status_priority_idx",
            partial(guests.list_families, list_status=GuestListStatus.WAITLIST),
        ),
        (
            "guest_members_family_id_idx",
            partial(guests.get_family, GuestFamilyId(UUID(int=3000))),
        ),
        (
            "guest_members_phone_idx",
            partial(guests.list_families, query="21900003000"),
        ),
        (
            "guest_members_last_confirmed_round_id_idx",
            partial(_delete_round, database, UUID(int=5)),
        ),
        (
            "buyers_linked_family_id_idx",
            partial(guests.delete_family, GuestFamilyId(UUID(int=50))),
        ),
        (
            "whatsapp_messages_created_at_idx",
            partial(whatsapp.list_messages, before=None, limit=51),
        ),
        (
            "whatsapp_messages_created_at_idx",
            partial(whatsapp.list_messages, before=wa_cursor, limit=51),
        ),
        (
            "whatsapp_messages_family_id_idx",
            partial(whatsapp.list_messages, before=None, limit=51, family_id=GuestFamilyId(UUID(int=3000))),
        ),
        (
            "whatsapp_messages_member_id_idx",
            partial(guests.delete_member, GuestMemberId(UUID(int=49))),
        ),
        (
            "whatsapp_messages_round_id_idx",
            partial(_delete_round, database, UUID(int=6)),
        ),
        (
            "checkin_pins_created_at_idx",
            partial(checkin.list_pins, limit=50),
        ),
        (
            "checkin_events_synced_at_idx",
            partial(
                checkin.sync_events,
                (),
                operator_label="Recepção",
                since=now - timedelta(hours=24),
                now=now,
            ),
        ),
        (
            "checkin_events_family_id_idx",
            partial(guests.delete_family, GuestFamilyId(UUID(int=51))),
        ),
        (
            "checkin_events_member_time_idx",
            partial(guests.delete_member, GuestMemberId(UUID(int=48))),
        ),
    )


async def test_the_busy_queries_go_through_their_indexes(database_url: SecretStr) -> None:
    _ = query(database_url, _MONTHS_OF_ORDERS)
    _ = query(database_url, "VACUUM ANALYZE")
    # Uma tabela de poucas páginas se lê inteira mais depressa do que pelo índice.
    sizes = query(database_url, "SELECT relname FROM pg_class WHERE relkind = 'r' AND relpages > 50")
    large = {row["relname"] for row in sizes}
    served: set[object] = set()
    async with _explained(database_url) as (database, take_steps):
        # Nenhum índice serve a esta: é a prova de que uma leitura inteira aparece no plano.
        async with database.connection() as connection:
            _ = await fetch_all(connection, "SELECT max(message) FROM orders", {})
        scans = [(step.kind, step.table, step.rows_read) for step in take_steps() if step.table in large]
        assert scans == [("Seq Scan", "orders", 6000)]
        for index, run in _busy_queries(database):
            assert await run(), run
            steps = take_steps()
            assert index in {step.index for step in steps}, run
            assert [step for step in steps if step.kind == "Seq Scan" and step.table in large] == [], run
            # Um índice lido quase inteiro custa tanto quanto a tabela: é o de uma página que perdeu o cursor.
            assert [step for step in steps if step.index and step.rows_read > 600] == [], run
            served.add(index)
    # Um índice que não atende a nenhuma delas só encareceria as gravações. Os das restrições não terminam em "_idx".
    extra = query(database_url, r"SELECT indexname FROM pg_indexes WHERE indexname LIKE '%\_idx'")
    assert {row["indexname"] for row in extra} <= served
