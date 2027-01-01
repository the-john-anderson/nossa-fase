# Copyright 2026 John e Laila
"""Expurgo LGPD contra o esquema real, em um banco PostgreSQL novo para cada teste."""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, LiteralString, cast
from uuid import UUID, uuid4, uuid5

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.sql import SQL, Composed, Identifier, Placeholder

import lgpd_purge
from lgpd_purge import (
    EXIT_BEFORE_DEADLINE,
    EXIT_ERROR,
    EXIT_NO_DATABASE,
    EXIT_OK,
    EXIT_ORDER_NOT_FOUND,
    EXIT_PENDING,
    Arguments,
    Order,
    connection_string,
    main,
)

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from concurrent.futures import Future

    type Row = tuple[object, ...]

# O padrão é o serviço "postgres" do docker-compose.yml. O usuário precisa poder criar bancos.
SERVER_URL: Final = os.environ.get(
    "NOSSAFASE_TEST_DATABASE_URL", "postgresql://nossafase:nossafase@127.0.0.1:5432/postgres"
)
SCRIPT: Final = Path(lgpd_purge.__file__).resolve()
BACKEND_DB: Final = SCRIPT.parent.parent / "backend" / "app" / "infra" / "db"

PAID: Final = UUID("0198a5b2-1111-7000-8000-000000000001")
CARD: Final = UUID("0198a5b2-2222-7000-8000-000000000002")
PENDING: Final = UUID("0198a5b2-3333-7000-8000-000000000003")
ERASED: Final = UUID("0198a5b2-4444-7000-8000-000000000004")
DECLINED: Final = UUID("0198a5b2-5555-7000-8000-000000000005")
TWO_CARDS: Final = UUID("0198a5b2-6666-7000-8000-000000000006")
BOLETO: Final = UUID("0198a5b2-7777-7000-8000-000000000007")
PIX_AUTOMATIC: Final = UUID("0198a5b2-8888-7000-8000-000000000008")
UNKNOWN: Final = UUID("0198a5b2-9999-7000-8000-000000000009")
QUADRO: Final = UUID("0198a5b2-aaaa-7000-8000-00000000000a")
# O código do cliente no Asaas que `plant_pix_automatic` grava.
CUSTOMER: Final = f"cus_{PIX_AUTOMATIC}"
BOLETO_LINE: Final = "46191110000000000000000000000000198765000032100"
BOLETO_BARCODE: Final = "46191987650000321001110000000000000000000000"

CREATED_AT: Final = datetime(2027, 2, 1, 12, 0, tzinfo=UTC)
PAID_AT: Final = datetime(2027, 2, 1, 12, 5, tzinfo=UTC)
# 24/11/2027 às 23:59 e 25/11/2027 à meia-noite, em Brasília.
DAY_BEFORE: Final = datetime(2027, 11, 25, 2, 59, tzinfo=UTC)
DEADLINE: Final = datetime(2027, 11, 25, 3, 0, tzinfo=UTC)

# Cada dado pessoal plantado começa com esta marca, seguida do código do pedido.
MARK: Final = "CANARIO:"
NO_MESSAGE: Final[dict[str, object]] = {"immortal_tier": "none", "nickname": None, "message": None}
NO_PIX: Final[dict[str, object]] = {"pix_qr_code": None, "pix_copy_paste": None, "pix_expires_at": None}
NO_DATA: Final[dict[str, object]] = {
    **NO_PIX,
    "nickname": None,
    "message": None,
    "payer_name": None,
    "payer_email": None,
    "fingerprint": "",
    "anonymized_at": datetime(2027, 3, 1, 12, 0, tzinfo=UTC),
}

COUNT_RELATED: Final = """
SELECT (SELECT count(*) FROM mural_entries), (SELECT count(*) FROM order_tokens), (SELECT count(*) FROM email_outbox)
"""
# O mesmo limite das conexões do site (backend/app/infra/db/database.py).
SITE_LIMITS: Final = "-c lock_timeout=5s"
LOCK_ORDER: Final = "SELECT 1 FROM orders WHERE id = %(id)s FOR UPDATE"
# O que o site grava quando um pagamento é confirmado e o convidado abre o pedido em outra aba.
PAYMENT: Final = (
    LOCK_ORDER,
    "UPDATE orders SET status = 'paid', paid_at = %(at)s WHERE id = %(id)s",
    """
    INSERT INTO mural_entries (id, order_id, published_at)
    SELECT %(new_id)s, id, %(at)s FROM orders WHERE id = %(id)s AND message IS NOT NULL
    ON CONFLICT (order_id) DO NOTHING
    """,
    """
    INSERT INTO email_outbox (id, order_id, kind, next_attempt_at, created_at)
    VALUES (%(new_id)s, %(id)s, 'couple_alert', %(at)s, %(at)s)
    """,
    """
    INSERT INTO order_tokens (token_hash, order_id, created_at)
    SELECT %(token)s, id, %(at)s FROM orders WHERE id = %(id)s AND anonymized_at IS NULL
    """,
)


class Site:
    """O banco de um site no ar."""

    def __init__(self, url: str, connection: psycopg.Connection) -> None:
        """Guarda o endereço e uma conexão sem transação aberta."""
        self.url: str = url
        self.connection: psycopg.Connection = connection

    def rows(self, sql: LiteralString | Composed, parameters: Mapping[str, object] | None = None) -> list[Row]:
        """Executa e lê tudo."""
        cursor = self.connection.execute(sql, parameters)
        return [] if cursor.description is None else cast("list[Row]", cursor.fetchall())

    def insert(self, table: str, **values: object) -> None:
        """Grava uma linha, com as colunas pelo nome."""
        columns = SQL(", ").join(map(Identifier, values))
        marks = SQL(", ").join(map(Placeholder, values))
        _ = self.rows(SQL("INSERT INTO {} ({}) VALUES ({})").format(Identifier(table), columns, marks), values)

    def plant(self, order_id: UUID, status: str, **changes: object) -> None:
        """Cria um pedido completo, com a marca em cada dado pessoal. `changes` troca colunas de `orders`."""
        mark = f"{MARK}{order_id}:"
        order: dict[str, object] = {
            "id": order_id,
            "idempotency_key": uuid5(order_id, "chave"),
            "status": status,
            "charge_state": "created",
            "method": "pix",
            "installments": 1,
            "gifts_cents": 32000,
            "immortal_cents": 5000,
            "immortal_tier": "gold",
            "nickname": f"{mark}apelido",
            "message": f"{mark}recado",
            "payer_name": f"{mark}nome",
            "payer_email": f"{mark}email",
            "gateway_payment_id": f"pay_{order_id}",
            "pix_qr_code": f"{mark}qr",
            "pix_copy_paste": f"{mark}payload",
            "pix_expires_at": datetime(2027, 2, 2, 12, 0, tzinfo=UTC),
            "fingerprint": f"{mark}assinatura",
            "created_at": CREATED_AT,
            "paid_at": PAID_AT if status in {"paid", "refunded"} else None,
            "privacy_version": "2026-12-28",
            "privacy_accepted_at": CREATED_AT,
        }
        self.insert("orders", **(order | changes))
        merged = order | changes
        if isinstance(email := merged["payer_email"], str) and isinstance(name := merged["payer_name"], str):
            self.insert(
                "buyers",
                id=uuid5(order_id, "comprador"),
                email_normalized=email.lower(),
                full_name=name,
                phone="21999998888",
                has_paid_order=status == "paid",
                orders_count=1,
                last_order_status=status,
                last_order_at=CREATED_AT,
                created_at=CREATED_AT,
                updated_at=CREATED_AT,
            )
        line: dict[str, object] = {"item_id": "sofa", "item_name": "Sofá", "amount_cents": 32000, "price_cents": 320000}
        self.insert("order_lines", order_id=order_id, position=0, **line)
        self.insert("order_tokens", order_id=order_id, token_hash=f"{mark}token", created_at=CREATED_AT)
        self.insert("mural_entries", id=uuid5(order_id, "mural"), order_id=order_id, published_at=PAID_AT)
        self.insert(
            "email_outbox",
            id=uuid5(order_id, "e-mail"),
            order_id=order_id,
            kind="guest_receipt",
            status="sent",
            next_attempt_at=PAID_AT,
            created_at=PAID_AT,
        )
        self.insert(
            "refund_requests",
            order_id=order_id,
            state="awaiting_couple",
            reason="other",
            comment=f"{mark}comentario",
            requested_at=PAID_AT,
        )

    def plant_two_cards(self) -> None:
        """Cria um pedido pago com dois cartões."""
        self.plant(TWO_CARDS, "paid", method="two_cards", **NO_PIX)
        for position, installments, code in ((1, 1, None), (2, 3, "ins_card_2")):
            self.insert(
                "order_cards",
                order_id=TWO_CARDS,
                position=position,
                amount_cents=18500,
                installments=installments,
                payment_id=f"pay_card_{position}",
                installment_id=code,
            )

    def plant_boleto(self) -> None:
        """Cria um pedido de boleto que venceu sem pagamento."""
        boleto = {
            "boleto_line": BOLETO_LINE,
            "boleto_barcode": BOLETO_BARCODE,
            "boleto_due_date": date(2027, 2, 8),
        }
        self.plant(BOLETO, "expired", method="boleto", **NO_PIX, **boleto)

    def plant_pix_automatic(self, status: str, plan_status: str, installments: tuple[str, str, str]) -> None:
        """Cria um pedido de Pix Automático em 3x, com a situação dada em cada parcela."""
        self.plant(PIX_AUTOMATIC, status, method="pix_automatic", installments=3)
        self.insert(
            "pix_automatic_plans",
            order_id=PIX_AUTOMATIC,
            status=plan_status,
            first_cents=12334,
            installment_cents=12333,
            start_date=date(2027, 3, 1),
            finish_date=date(2027, 4, 11),
            authorization_id=f"auth_{PIX_AUTOMATIC}",
            conciliation_id=f"conc_{PIX_AUTOMATIC}",
            customer_id=CUSTOMER,
        )
        for number, installment_status in enumerate(installments, start=1):
            self.insert(
                "pix_automatic_installments",
                order_id=PIX_AUTOMATIC,
                number=number,
                amount_cents=12334 if number == 1 else 12333,
                due_date=date(2027, number + 1, 1),
                status=installment_status,
            )

    def customer_code(self) -> object:
        """O código do cliente no Asaas que ficou no pedido de Pix Automático."""
        sql = "SELECT customer_id FROM pix_automatic_plans WHERE order_id = %(id)s"
        return self.rows(sql, {"id": PIX_AUTOMATIC})[0][0]

    def dump(self, *, without: UUID | None = None) -> dict[str, list[str]]:
        """Todas as linhas de todas as tabelas, como texto. `without` deixa de fora as de um pedido."""
        tables = self.rows("SELECT tablename::text FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
        select = SQL("SELECT to_jsonb(line)::text FROM {} AS line ORDER BY 1")
        return {
            name: [
                str(content)
                for (content,) in self.rows(select.format(Identifier(name)))
                if without is None or str(without) not in str(content)
            ]
            for name in (str(table) for (table,) in tables)
        }

    def personal_data_left(self) -> set[UUID]:
        """Pedidos cuja marca ainda aparece em alguma tabela."""
        return {UUID(found) for found in cast("list[str]", re.findall(f"{MARK}([0-9a-f-]+)", str(self.dump())))}

    @contextmanager
    def operation(self, name: str) -> Generator[psycopg.Connection]:
        """Uma operação do site em outra conexão, em aberto até o COMMIT."""
        with closing(psycopg.connect(self.url, application_name=name, options=SITE_LIMITS)) as connection:
            yield connection

    def wait_until_blocked(self, name: str) -> None:
        """Espera a conexão com este nome parar em uma trava, sem depender de um tempo fixo."""
        limit = time.monotonic() + 10
        while not self.rows(
            """
            SELECT 1 FROM pg_stat_activity
            WHERE datname = current_database() AND application_name = %(name)s AND wait_event_type = 'Lock'
            """,
            {"name": name},
        ):
            assert time.monotonic() < limit, f"{name} não parou em nenhuma trava"
            time.sleep(0.005)


@contextmanager
def new_site() -> Generator[Site]:
    """Cria um banco com as migrações de verdade e um pedido de cada situação, e o apaga no fim."""
    name = f"nossafase_expurgo_{uuid4().hex}"
    url = make_conninfo(SERVER_URL, dbname=name)
    with psycopg.connect(SERVER_URL, autocommit=True) as admin:
        _ = admin.execute(SQL("CREATE DATABASE {} TEMPLATE template0").format(Identifier(name)))
        try:
            with psycopg.connect(url, autocommit=True, options=SITE_LIMITS) as connection:
                for migration in sorted((BACKEND_DB / "migrations").glob("*.sql")):
                    _ = connection.execute(migration.read_bytes())
                site = Site(url, connection)
                site.plant(PAID, "paid")
                site.plant(CARD, "paid", **NO_MESSAGE)
                site.plant(PENDING, "pending")
                site.plant(ERASED, "refunded", **NO_DATA)
                site.plant(DECLINED, "declined")
                yield site
        finally:
            # FORCE: um teste que falhou no meio pode ter deixado uma conexão aberta.
            _ = admin.execute(SQL("DROP DATABASE {} WITH (FORCE)").format(Identifier(name)))


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Generator[Site]:
    """O site cujo banco está na variável de ambiente, como no container do backend."""
    with new_site() as planted:
        monkeypatch.setenv("NOSSAFASE_DATABASE_URL", planted.url)
        yield planted


def run(*argv: str, now: datetime = DEADLINE) -> int:
    """Roda a linha de comando no banco da variável de ambiente."""
    return main(argv, now=now)


@contextmanager
def purge_blocked(site: Site, *argv: str) -> Generator[Future[int]]:
    """Roda o expurgo em outra thread e só segue quando ele para em uma trava."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(run, *argv)
        site.wait_until_blocked("lgpd_purge")
        yield running


def pay(connection: psycopg.Connection, order_id: UUID) -> None:
    """Grava um pagamento como o site faz, sem confirmar."""
    token = f"{MARK}{order_id}:outro-token"
    for statement in PAYMENT:
        _ = connection.execute(statement, {"id": order_id, "new_id": uuid4(), "at": PAID_AT, "token": token})


def button_statements() -> list[bytes]:
    """Os comandos do botão, lidos do código do backend: os dois projetos não têm pacotes em comum."""
    sources = [(BACKEND_DB / name).read_text(encoding="utf-8") for name in ("admin.py", "order_rules.py", "buyers.py")]
    nodes = [node for source in sources for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Constant)]
    texts = [node.value for node in nodes if isinstance(node.value, str)]
    # O pedido primeiro: o código do cliente e o comprador só saem dos que já estão anonimizados.
    return [
        text.encode()
        for start in ("UPDATE orders ", "UPDATE pix_automatic_plans ", "UPDATE refund_requests ", "DELETE ")
        for text in texts
        if text.startswith(start) and text != "DELETE FROM buyers WHERE id = %(id)s"
    ]


def test_planted_data_is_in_the_tables(site: Site) -> None:
    """Sem isto, procurar a marca nas tabelas não provaria nada."""
    assert site.personal_data_left() == {PAID, CARD, PENDING, ERASED, DECLINED}


def test_general_purge_waits_for_the_deadline_in_brasilia(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Um minuto antes, recusa. No dia, ou com autorização explícita, apaga."""
    before = site.dump()
    assert run(now=DAY_BEFORE) == EXIT_BEFORE_DEADLINE
    assert "a partir de 25/11/2027. Nada foi alterado." in capsys.readouterr().err
    assert site.dump() == before

    assert run("--force-before-deadline", "--include-pending", now=DAY_BEFORE) == EXIT_OK
    assert site.personal_data_left() == set()


def test_dry_run_only_counts(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """A simulação vale antes do prazo, não muda nada e não mostra dado pessoal."""
    before = site.dump()
    assert run("--dry-run", now=DAY_BEFORE) == EXIT_OK
    assert site.dump() == before

    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.splitlines() == [
        "2027-11-25T02:59:00+00:00 lgpd_purge, todos os pedidos: simulação, nada foi alterado",
        "  pedidos com dados pessoais: 3 (recusados: 1, pagos: 2)",
        "  recados no mural: 4",
        "  credenciais de acompanhamento: 4",
        "  registros de e-mail: 4",
        "  compradores: 3",
        "  famílias convidadas: 0",
        "  eventos de check-in: 0",
        "  PINs de check-in: 0",
        "  pedidos anonimizados antes: 1",
        "  pedidos à espera de pagamento, mantidos: 1",
        "O expurgo geral só é liberado a partir de 25/11/2027.",
        "Os pedidos à espera de pagamento ainda têm dados pessoais. Rode de novo quando terminarem.",
    ]


def test_the_database_itself_refuses_to_write_in_a_dry_run(
    site: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Mesmo que um defeito pusesse uma gravação no meio da simulação, a transação só de leitura a recusaria."""
    monkeypatch.setattr(
        lgpd_purge,
        "COUNT_RELATED",
        "UPDATE orders SET nickname = NULL RETURNING 0 AS mural_entries, 0 AS order_tokens, 0 AS emails, "
        "0 AS buyers, 0 AS guest_families, 0 AS checkin_events, 0 AS checkin_pins",
    )
    before = site.dump()
    assert run("--dry-run") == EXIT_ERROR
    assert capsys.readouterr().err == "lgpd_purge: erro no banco (ReadOnlySqlTransaction 25006). Nada foi alterado.\n"
    assert site.dump() == before


def test_general_purge_leaves_only_pending_orders(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Some até o que sobrou ligado a um pedido anonimizado antes. O pendente fica, e o código avisa."""
    assert run() == EXIT_PENDING
    assert site.personal_data_left() == {PENDING}
    first = site.rows("SELECT id, anonymized_at FROM orders ORDER BY id")

    assert run() == EXIT_PENDING
    assert site.rows("SELECT id, anonymized_at FROM orders ORDER BY id") == first
    assert "pedidos com dados pessoais: 0\n" in capsys.readouterr().out

    assert run("--include-pending") == EXIT_OK
    assert site.personal_data_left() == set()
    assert site.rows("SELECT count(*) FROM buyers") == [(0,)]
    # O pedido de devolução fica sem o texto: apagar a linha faria um estorno em andamento ser esquecido.
    refunds = site.rows("SELECT state, reason, comment FROM refund_requests")
    assert refunds == [("awaiting_couple", None, None)] * 5
    assert MARK not in capsys.readouterr().out
    # Um pendente já limpo não conta mais como mantido.
    assert run() == EXIT_OK


def test_single_order_keeps_the_accounting_and_everybody_else(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Atende um convidado antes do prazo. O que sobra do pedido dele não o identifica."""
    others = site.dump(without=PAID)
    assert run("--order", str(PAID), now=DAY_BEFORE) == EXIT_OK
    output = capsys.readouterr().out
    assert f"pedido {PAID}: dados pessoais apagados" in output
    assert "pedidos com dados pessoais: 1 (pagos: 1)" in output
    assert "mantidos: 0" in output
    assert MARK not in output

    assert PAID not in site.personal_data_left()
    assert site.dump(without=PAID) == others
    kept = site.rows(
        """
        SELECT o.status, o.gifts_cents, o.immortal_tier, o.immortal_cents, o.gateway_payment_id, o.paid_at,
               o.privacy_version, o.privacy_accepted_at, o.anonymized_at, l.item_name, l.amount_cents
        FROM orders AS o JOIN order_lines AS l ON l.order_id = o.id WHERE o.id = %(id)s
        """,
        {"id": PAID},
    )
    assert kept == [
        ("paid", 32000, "gold", 5000, f"pay_{PAID}", PAID_AT, "2026-12-28", CREATED_AT, DAY_BEFORE, "Sofá", 32000)
    ]


def test_the_rule_is_the_same_as_the_button(site: Site) -> None:
    """Dois sites iguais, um limpo pelo script e o outro pelo SQL do botão do painel, terminam com o mesmo conteúdo."""
    with new_site() as other:
        for place in (site, other):
            place.plant_two_cards()
            place.plant_boleto()
            place.plant_pix_automatic("paid", "active", ("paid", "scheduled", "scheduled"))
        for order_id in (PAID, CARD, DECLINED, TWO_CARDS, BOLETO, PIX_AUTOMATIC):
            assert run("--order", str(order_id)) == EXIT_OK
            (email,) = other.rows("SELECT payer_email FROM orders WHERE id = %(id)s", {"id": order_id})[0]
            for statement in button_statements():
                _ = other.connection.execute(statement, {"id": order_id, "at": DEADLINE, "email": email})
        assert site.personal_data_left() == {PENDING, ERASED}
        assert site.dump() == other.dump()


def test_refusals_change_nothing(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Cada recusa tem seu código, e o banco continua igual."""
    before = site.dump()
    assert run("--order", str(UNKNOWN)) == EXIT_ORDER_NOT_FOUND
    assert run("--order", str(PENDING)) == EXIT_PENDING
    assert capsys.readouterr().err.count("Nada foi alterado.") == 2
    with pytest.raises(SystemExit, match="2"):
        _ = run("--order", "nao-e-um-codigo")
    assert site.dump() == before


@pytest.mark.parametrize(
    ("body", "error"),
    [
        pytest.param(
            "RAISE EXCEPTION 'pagador %', OLD.payer_name USING DETAIL = OLD.payer_email",
            "RaiseException P0001",
            id="comando-recusado",
        ),
        pytest.param("PERFORM pg_terminate_backend(pg_backend_pid())", "AdminShutdown 57P01", id="conexao-derrubada"),
    ],
)
def test_failure_in_the_middle_rolls_everything_back(
    site: Site, capsys: pytest.CaptureFixture[str], body: LiteralString, error: str
) -> None:
    """Uma transação só: o mural, apagado antes do erro, volta junto. A mensagem do banco não chega à saída."""
    _ = site.rows(f"CREATE FUNCTION stop() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN {body}; RETURN NEW; END $$")
    _ = site.rows("CREATE TRIGGER stop BEFORE UPDATE ON orders FOR EACH ROW EXECUTE FUNCTION stop()")
    before = site.dump()
    assert run("--order", str(PAID)) == EXIT_ERROR
    assert capsys.readouterr().err == f"lgpd_purge: erro no banco ({error}). Nada foi alterado.\n"
    assert site.dump() == before


def test_failure_at_the_commit_makes_no_promise(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Se a conexão cai na hora de confirmar, não dá para saber o que valeu. Rodar de novo resolve."""
    _ = site.rows(
        "CREATE FUNCTION hang_up() RETURNS trigger LANGUAGE plpgsql "
        "AS $$ BEGIN PERFORM pg_terminate_backend(pg_backend_pid()); RETURN NULL; END $$"
    )
    _ = site.rows(
        "CREATE CONSTRAINT TRIGGER hang_up AFTER UPDATE ON orders DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION hang_up()"
    )
    assert run("--order", str(PAID)) == EXIT_ERROR
    error = capsys.readouterr().err
    assert "A confirmação falhou (AdminShutdown 57P01), e não dá para saber se os dados saíram." in error
    assert "Nada foi alterado" not in error

    _ = site.rows("DROP TRIGGER hang_up ON orders")
    assert run("--order", str(PAID)) == EXIT_OK
    assert PAID not in site.personal_data_left()


@pytest.mark.parametrize(
    ("limit", "reason"),
    [("LOCK_TIMEOUT", "está em uso há mais de 50ms"), ("STATEMENT_TIMEOUT", "demorou mais de 50ms em um comando")],
    ids=["trava", "comando"],
)
def test_an_order_in_use_makes_the_purge_give_up(
    site: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], limit: str, reason: str
) -> None:
    """Com um pedido preso por outra transação, a simulação não espera, e o expurgo desiste inteiro. Depois termina."""
    before = site.dump()
    with site.operation("site") as other:
        _ = other.execute(LOCK_ORDER, {"id": CARD})
        assert run("--dry-run") == EXIT_OK
        with monkeypatch.context() as patch:
            patch.setattr(lgpd_purge, limit, "50ms")
            assert run() == EXIT_ERROR
    error = capsys.readouterr().err
    assert reason in error
    assert "Nada foi alterado. Rode de novo" in error
    assert site.dump() == before

    assert run() == EXIT_PENDING
    assert site.personal_data_left() == {PENDING}


def test_a_frozen_purge_lets_go_of_the_orders(
    site: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Se o script para no meio, com os pedidos travados, o próprio banco desfaz tudo e os solta."""
    before = site.dump()

    def freeze(_args: Arguments, found: list[Order]) -> list[Order]:
        # O site só consegue o pedido depois de o banco encerrar a conexão do expurgo.
        assert site.rows(LOCK_ORDER, {"id": PAID}) == [(1,)]
        return found

    monkeypatch.setattr(lgpd_purge, "IDLE_TIMEOUT", "50ms")
    monkeypatch.setattr(lgpd_purge, "select_reached", freeze)
    assert run() == EXIT_ERROR
    assert "(IdleInTransactionSessionTimeout 25P03). Nada foi alterado." in capsys.readouterr().err
    assert site.dump() == before


@pytest.mark.parametrize("scope", [(), ("--order", str(PENDING))], ids=["geral", "um-pedido"])
def test_a_payment_in_progress_does_not_escape(
    site: Site, capsys: pytest.CaptureFixture[str], scope: tuple[str, ...]
) -> None:
    """O pagamento começou antes e só termina durante a espera. O pedido e tudo o que ele acabou de gravar saem."""
    with site.operation("site") as webhook:
        pay(webhook, PENDING)
        with purge_blocked(site, *scope) as purge:
            webhook.commit()
            assert purge.result(timeout=10) == EXIT_OK
    assert PENDING not in site.personal_data_left()
    order = {"id": PENDING}
    assert site.rows("SELECT status, paid_at FROM orders WHERE id = %(id)s", order) == [("paid", PAID_AT)]
    for table in ("mural_entries", "order_tokens", "email_outbox"):
        count = SQL("SELECT count(*) FROM {} WHERE order_id = %(id)s").format(Identifier(table))
        assert site.rows(count, order) == [(0,)]
    output = capsys.readouterr().out
    assert ("pagos: 1" if scope else "pagos: 3") in output
    assert "mantidos: 0" in output


def test_orders_that_change_during_the_wait_are_erased_too(site: Site) -> None:
    """O expurgo está parado no primeiro pedido quando outro é pago e um novo chega e também é pago."""
    first, newcomer = UUID("0198a5b2-0000-7000-8000-000000000000"), UUID("0198a5b2-aaaa-7000-8000-00000000000a")
    site.plant(first, "paid")
    with site.operation("site") as other:
        _ = other.execute(LOCK_ORDER, {"id": first})
        with purge_blocked(site) as purge:
            # O menor código é o primeiro a ser travado, mesmo gravado por último: os outros ainda estão livres.
            pay(site.connection, PENDING)
            site.plant(newcomer, "paid")
            other.rollback()
            assert purge.result(timeout=10) == EXIT_OK
    assert site.personal_data_left() == set()


def test_a_payment_that_arrives_in_the_middle_waits_and_counts(site: Site) -> None:
    """O expurgo já travou os pedidos. O pagamento espera, vale sobre o pedido já limpo e não traz nada de volta."""
    with (
        site.operation("fila") as queue,
        site.operation("pagamento") as webhook,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        _ = queue.execute("UPDATE email_outbox SET attempts = 1 WHERE order_id = %(id)s", {"id": PAID})
        with purge_blocked(site, "--include-pending") as purge:
            # Nem um token ou e-mail novo entra: a chave estrangeira deles pede esta trava, a mais fraca de todas.
            assert site.rows("SELECT id FROM orders FOR KEY SHARE SKIP LOCKED") == []
            payment = pool.submit(pay, webhook, PENDING)
            site.wait_until_blocked("pagamento")
            queue.commit()
            assert purge.result(timeout=10) == EXIT_OK
        payment.result(timeout=10)
        webhook.commit()
    assert site.personal_data_left() == set()
    order = site.rows("SELECT status, paid_at, anonymized_at FROM orders WHERE id = %(id)s", {"id": PENDING})
    assert order == [("paid", PAID_AT, DEADLINE)]
    # Só o aviso ao casal, que não tem dado do convidado.
    assert site.rows("SELECT order_id, kind FROM email_outbox") == [(PENDING, "couple_alert")]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param("DROP SCHEMA public CASCADE; CREATE SCHEMA public", id="vazio"),
        pytest.param("DROP TABLE refund_requests", id="sem-uma-tabela"),
        pytest.param("ALTER TABLE pix_automatic_plans RENAME customer_id TO code", id="sem-uma-coluna"),
    ],
)
def test_unknown_schema_is_explained(site: Site, capsys: pytest.CaptureFixture[str], change: LiteralString) -> None:
    """Banco vazio ou de outra versão do site: a simulação já acusa, e o expurgo não muda nada."""
    _ = site.rows(change)
    before = site.dump()
    assert (run("--dry-run"), run()) == (EXIT_NO_DATABASE, EXIT_NO_DATABASE)
    assert capsys.readouterr().err.count("Suba antes a versão atual do site. Nada foi alterado.") == 2
    assert site.dump() == before


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        pytest.param("", "Falta a variável NOSSAFASE_DATABASE_URL", id="sem-variavel"),
        pytest.param("sqlite:////data/nossafase.db", "não é uma URL do PostgreSQL", id="outro-banco"),
        pytest.param("postgresql://nossafase:segredo@127.0.0.1:1/nossafase", "Connection refused", id="sem-resposta"),
    ],
)
def test_no_access_to_the_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], url: str, reason: str
) -> None:
    """O motivo aparece, e o código é o mesmo."""
    monkeypatch.setenv("NOSSAFASE_DATABASE_URL", url)
    assert run() == EXIT_NO_DATABASE
    error = capsys.readouterr().err
    assert reason in error
    assert "Nada foi alterado." in error


@pytest.mark.parametrize("separator", ["", "@", "/", "%", " ", ":", "?", "#", ",", "@:", "@,", "@/", "@?", "/?", "@["])
def test_the_password_never_shows_up(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], separator: str
) -> None:
    """Senha errada, inteira ou com um caractere que quebra a URL: nem um pedaço dela aparece."""
    server = conninfo_to_dict(SERVER_URL)
    address = f"{server['host']}:{server['port']}"
    monkeypatch.setenv("NOSSAFASE_DATABASE_URL", f"postgresql://nossafase:Xq7{separator}Zk9@{address}/postgres")
    assert run() == EXIT_NO_DATABASE
    output = capsys.readouterr()
    assert output.err.startswith("lgpd_purge: ")
    assert not re.search("xq7|zk9", output.out + output.err, re.IGNORECASE)


def test_the_address_is_used_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    """A conexão exige a mesma criptografia que a do site. Os padrões só completam o que a URL não diz."""
    url = "postgresql://nossafase:s%40nha@banco.example/site?sslmode=verify-full&connect_timeout=3"
    monkeypatch.setenv("NOSSAFASE_DATABASE_URL", url)
    assert conninfo_to_dict(connection_string()) == {
        "user": "nossafase",
        "password": "s@nha",
        "host": "banco.example",
        "dbname": "site",
        "sslmode": "verify-full",
        "connect_timeout": "3",
        "application_name": "lgpd_purge",
    }


def test_runs_from_standard_input_with_nothing_but_psycopg(site: Site, tmp_path: Path) -> None:
    """Do jeito documentado: python lê o script pela entrada padrão. O -S tira os pacotes instalados, menos este."""
    for package in Path(psycopg.__file__).parents[1].glob("psycopg*"):
        (tmp_path / package.name).symlink_to(package)
    result = subprocess.run(
        [sys.executable, "-S", "-", "--order", str(PAID)],
        input=SCRIPT.read_text(encoding="utf-8"),
        capture_output=True,
        check=False,
        cwd=tmp_path,
        encoding="utf-8",
        env={"NOSSAFASE_DATABASE_URL": site.url},
        timeout=60,
    )
    assert (result.returncode, result.stderr) == (EXIT_OK, "")
    assert "dados pessoais apagados" in result.stdout
    assert PAID not in site.personal_data_left()


def test_two_cards_purge_keeps_the_values(site: Site) -> None:
    """Expurgar um pedido em dois cartões preserva valores e códigos em order_cards."""
    site.plant_two_cards()
    assert run("--order", str(TWO_CARDS), now=DAY_BEFORE) == EXIT_OK
    assert TWO_CARDS not in site.personal_data_left()
    order = {"id": TWO_CARDS}
    erased = site.rows(
        "SELECT payer_name, payer_email, nickname, message, fingerprint, anonymized_at FROM orders WHERE id = %(id)s",
        order,
    )
    assert erased == [(None, None, None, None, "", DAY_BEFORE)]
    cards = site.rows(
        "SELECT position, amount_cents, installments, payment_id, installment_id FROM order_cards "
        "WHERE order_id = %(id)s ORDER BY position",
        order,
    )
    assert cards == [(1, 18500, 1, "pay_card_1", None), (2, 18500, 3, "pay_card_2", "ins_card_2")]


def test_boleto_purge_clears_the_codes(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Saem a linha digitável, o código de barras e o vencimento de um boleto que ninguém pagou."""
    site.plant_boleto()
    assert run("--order", str(BOLETO), now=DAY_BEFORE) == EXIT_OK
    assert "(expirados: 1)" in capsys.readouterr().out
    assert BOLETO not in site.personal_data_left()
    content = str(site.dump())
    assert BOLETO_LINE not in content
    assert BOLETO_BARCODE not in content
    erased = site.rows(
        """
        SELECT status, method, gifts_cents, gateway_payment_id, boleto_due_date, anonymized_at
        FROM orders WHERE id = %(id)s
        """,
        {"id": BOLETO},
    )
    assert erased == [("expired", "boleto", 32000, f"pay_{BOLETO}", None, DAY_BEFORE)]


@pytest.mark.parametrize("scope", [(), ("--order", str(QUADRO))], ids=["geral", "um-pedido"])
def test_quadro_order_loses_its_name_and_still_counts(
    site: Site, capsys: pytest.CaptureFixture[str], scope: tuple[str, ...]
) -> None:
    """O nome no quadro sai da lista do casal. O presente continua na conta, sem nome nenhum."""
    mark = f"{MARK}{QUADRO}:"
    quadro: dict[str, object] = {"origin": "quadro", "frame_name": f"{mark}quadro"}
    site.plant(QUADRO, "paid", **NO_MESSAGE, **quadro, gifts_cents=15000, immortal_cents=0)
    supporter: LiteralString = (
        "SELECT payer_name, frame_name, nome_sugerido, amount_cents FROM v_quadro_apoiadores WHERE order_id = %(id)s"
    )
    assert site.rows(supporter, {"id": QUADRO}) == [(f"{mark}nome", f"{mark}quadro", f"{mark}quadro", 15000)]

    assert run("--include-pending", *scope) == EXIT_OK
    assert MARK not in capsys.readouterr().out
    assert QUADRO not in site.personal_data_left()
    assert site.rows(supporter, {"id": QUADRO}) == [(None, None, None, 15000)]


def test_pix_automatic_purge_keeps_the_installments(site: Site) -> None:
    """Saem os dados pessoais e o QR Code. Ficam a autorização, o cronograma e, para cobrar o resto, o cliente."""
    site.plant_pix_automatic("paid", "active", ("paid", "scheduled", "scheduled"))
    assert run("--order", str(PIX_AUTOMATIC), now=DAY_BEFORE) == EXIT_OK
    assert PIX_AUTOMATIC not in site.personal_data_left()

    order = {"id": PIX_AUTOMATIC}
    plan = site.rows(
        """
        SELECT pix_expires_at, customer_id, authorization_id, conciliation_id, plan.status, first_cents,
               installment_cents
        FROM orders JOIN pix_automatic_plans AS plan ON plan.order_id = orders.id WHERE orders.id = %(id)s
        """,
        order,
    )
    codes = (CUSTOMER, f"auth_{PIX_AUTOMATIC}", f"conc_{PIX_AUTOMATIC}")
    assert plan == [(None, *codes, "active", 12334, 12333)]
    installments = site.rows(
        "SELECT number, amount_cents, due_date, status FROM pix_automatic_installments "
        "WHERE order_id = %(id)s ORDER BY number",
        order,
    )
    assert installments == [
        (1, 12334, date(2027, 2, 1), "paid"),
        (2, 12333, date(2027, 3, 1), "scheduled"),
        (3, 12333, date(2027, 4, 1), "scheduled"),
    ]


@pytest.mark.parametrize(
    ("status", "plan_status", "installments"),
    [
        pytest.param("paid", "active", ("paid", "paid", "created"), id="todas-as-parcelas-criadas"),
        pytest.param("paid", "cancelled", ("paid", "scheduled", "scheduled"), id="autorizacao-encerrada"),
        pytest.param("refunded", "active", ("refunded", "scheduled", "scheduled"), id="pedido-devolvido"),
        pytest.param("pending", "created", ("created", "scheduled", "scheduled"), id="nunca-pago"),
    ],
)
def test_customer_code_goes_when_there_is_nothing_left_to_charge(
    site: Site, status: str, plan_status: str, installments: tuple[str, str, str]
) -> None:
    """Falta uma das três condições (pago, ativo e parcela por criar): o código sai."""
    site.plant_pix_automatic(status, plan_status, installments)
    assert site.customer_code() == CUSTOMER
    assert run("--include-pending") == EXIT_OK
    assert site.customer_code() is None


@pytest.mark.parametrize("scope", [(), ("--order", str(PIX_AUTOMATIC))], ids=["geral", "um-pedido"])
def test_customer_code_kept_before_goes_in_a_later_run(site: Site, scope: tuple[str, ...]) -> None:
    """O pedido já anonimizado perde o código assim que a última parcela é criada. A data do expurgo não muda."""
    site.plant_pix_automatic("paid", "active", ("paid", "paid", "scheduled"))
    assert run("--order", str(PIX_AUTOMATIC), now=DAY_BEFORE) == EXIT_OK
    assert site.customer_code() == CUSTOMER

    _ = site.rows("UPDATE pix_automatic_installments SET status = 'created' WHERE status = 'scheduled'")
    assert run("--include-pending", *scope) == EXIT_OK
    assert site.customer_code() is None
    erased_at = site.rows("SELECT anonymized_at FROM orders WHERE id = %(id)s", {"id": PIX_AUTOMATIC})
    assert erased_at == [(DAY_BEFORE,)]


def test_guest_families_are_erased_only_in_general_purge(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Expurgar um pedido mantém a lista de convidados; o expurgo geral apaga famílias e membros."""
    family_id = UUID("0198a5b2-cafe-7000-8000-000000000010")
    site.insert(
        "guest_families",
        id=family_id,
        invite_code="ABCD2345",
        qr_token="q" * 32,
        label="Família Canário",
        list_status="invited",
        priority=1,
        group_name="Amigos",
        max_slots=2,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )
    site.insert(
        "guest_members",
        id=UUID("0198a5b2-cafe-7000-8000-000000000011"),
        family_id=family_id,
        full_name="Canário Convidado",
        phone="21999991111",
        age_bracket="adult",
        is_head=True,
        added_by="admin",
        rsvp_status="confirmed",
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )

    site.insert(
        "checkin_pins",
        id=UUID("0198a5b2-cafe-7000-8000-000000000012"),
        pin_hash="a" * 64,
        label="Entrada",
        created_by_email="noivos@example.com",
        created_at=CREATED_AT,
        expires_at=PAID_AT,
    )
    site.insert(
        "checkin_events",
        event_id=UUID("0198a5b2-cafe-7000-8000-000000000013"),
        family_id=None,
        member_id=None,
        action="exceptional_entry",
        exceptional_name="Canário Extra",
        exceptional_notes=None,
        device_id="tablet-1",
        operator_label="Entrada",
        occurred_at=CREATED_AT,
        synced_at=CREATED_AT,
    )

    assert run("--order", str(PAID), now=DAY_BEFORE) == EXIT_OK
    out = capsys.readouterr().out
    assert "  famílias convidadas: 0\n" in out
    assert "  eventos de check-in: 0\n" in out
    assert "  PINs de check-in: 0\n" in out
    assert site.rows("SELECT count(*) FROM guest_families") == [(1,)]
    assert site.rows("SELECT count(*) FROM guest_members") == [(1,)]
    assert site.rows("SELECT count(*) FROM checkin_events") == [(1,)]
    assert site.rows("SELECT count(*) FROM checkin_pins") == [(1,)]

    assert run("--include-pending") == EXIT_OK
    out = capsys.readouterr().out
    assert "  famílias convidadas: 1\n" in out
    assert "  eventos de check-in: 1\n" in out
    assert "  PINs de check-in: 1\n" in out
    assert site.rows("SELECT count(*) FROM guest_families") == [(0,)]
    assert site.rows("SELECT count(*) FROM guest_members") == [(0,)]
    assert site.rows("SELECT count(*) FROM checkin_events") == [(0,)]
    assert site.rows("SELECT count(*) FROM checkin_pins") == [(0,)]
