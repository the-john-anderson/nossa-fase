# Copyright 2026 John e Laila
"""Expurgo LGPD contra o esquema real, conferido também nos bytes do arquivo do banco e do -wal."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import pytest

import lgpd_purge
from lgpd_purge import (
    EXIT_BEFORE_DEADLINE,
    EXIT_ERROR,
    EXIT_NO_DATABASE,
    EXIT_OK,
    EXIT_ORDER_NOT_FOUND,
    EXIT_PENDING,
    main,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

SCRIPT: Final = Path(lgpd_purge.__file__).resolve()
MIGRATIONS: Final = SCRIPT.parent.parent / "backend" / "app" / "infra" / "db" / "migrations"

PAID: Final = "0198a5b2-1111-7000-8000-000000000001"
CARD: Final = "0198a5b2-2222-7000-8000-000000000002"
PENDING: Final = "0198a5b2-3333-7000-8000-000000000003"
ERASED: Final = "0198a5b2-4444-7000-8000-000000000004"
LEGACY: Final = "0198a5b2-5555-7000-8000-000000000005"
PIX_AUTOMATIC: Final = "0198a5b2-8888-7000-8000-000000000008"
UNKNOWN: Final = "0198a5b2-9999-7000-8000-000000000009"
# O código do cliente no Asaas que `plant_pix_automatic` grava.
CUSTOMER: Final = f"cus_{PIX_AUTOMATIC}"

# 24/11/2027 às 23:59 e 25/11/2027 à meia-noite, em Brasília.
DAY_BEFORE: Final = datetime(2027, 11, 25, 2, 59, tzinfo=UTC)
DEADLINE: Final = datetime(2027, 11, 25, 3, 0, tzinfo=UTC)

# Cada dado pessoal plantado começa com esta marca, seguida do código do pedido.
MARK: Final = "CANARIO:"

INSERT_ORDER: Final = """
INSERT INTO orders (
    id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method, installments,
    payer_name, payer_email, gateway_payment_id, pix_qr_code, pix_copy_paste, pix_expires_at, idempotency_key,
    fingerprint, created_at, paid_at, privacy_version, privacy_accepted_at, anonymized_at
) VALUES (
    :id, :status, 'created', :nickname, :message, :tier, 32000, 5000, 'pix', 1,
    :payer_name, :payer_email, 'pay_' || :id, :pix, :pix, :pix_expires_at, 'chave-' || :id,
    :fingerprint, '2027-02-01T12:00:00+00:00', :paid_at, '2026-12-24', '2027-02-01T12:00:00+00:00', :anonymized_at
)
"""
INSERT_LEGACY_ORDER: Final = """
INSERT INTO orders (
    id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method, installments,
    payer_name, payer_email, idempotency_key, fingerprint, created_at
) VALUES (
    :id, 'paid', 'created', :mark || 'apelido', :mark || 'recado', 'none', 1000, 0, 'credit_card', 2,
    :mark || 'nome', :mark || 'email', 'chave-' || :id, :mark || 'assinatura', '2026-12-22T12:00:00+00:00'
)
"""
INSERT_RELATED: Final = (
    "INSERT INTO order_lines VALUES (:id, 0, 'sofa', 'Sofá', 32000, 320000)",
    "INSERT INTO order_tokens VALUES (:mark || 'token', :id, '2027-02-01T12:00:00+00:00')",
    "INSERT INTO mural_entries VALUES ('mural-' || :id, :id, 0, '2027-02-01T12:05:00+00:00')",
    """
    INSERT INTO email_outbox (id, order_id, kind, status, next_attempt_at, created_at)
    VALUES ('email-' || :id, :id, 'guest_receipt', 'sent', '2027-02-01T12:05:00+00:00', '2027-02-01T12:05:00+00:00')
    """,
    """
    INSERT INTO refund_requests (order_id, state, reason, comment, requested_at)
    VALUES (:id, 'awaiting_couple', 'other', :mark || 'comentario', '2027-02-02T12:00:00+00:00')
    """,
)

INSERT_PIX_AUTOMATIC: Final = """
INSERT INTO orders (
    id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method, installments,
    payer_name, payer_email, gateway_payment_id, pix_qr_code, pix_copy_paste, pix_expires_at, idempotency_key,
    fingerprint, created_at, paid_at, privacy_version, privacy_accepted_at, pix_auto_auth_id, pix_auto_status,
    pix_auto_conciliation_id, pix_auto_customer_id, pix_auto_start_date, pix_auto_finish_date, pix_auto_first_cents,
    pix_auto_installment_cents
) VALUES (
    :id, :status, 'created', :mark || 'apelido', :mark || 'recado', 'common', 30000, 100, 'pix_automatic', 3,
    :mark || 'nome', :mark || 'email', 'auth_' || :id, :mark || 'qr', :mark || 'payload',
    '2027-02-02T12:00:00+00:00', 'chave-' || :id, :mark || 'assinatura', '2027-02-01T12:00:00+00:00', :paid_at,
    '2026-12-28', '2027-02-01T12:00:00+00:00', 'auth_' || :id, :auth_status, 'conc_' || :id, 'cus_' || :id,
    '2027-03-01', '2027-04-11', 10034, 10033
)
"""
INSERT_INSTALLMENTS: Final = """
INSERT INTO order_installments (order_id, number, amount_cents, due_date, status, payment_id, paid_at)
VALUES
    (:id, 1, 10034, '2027-02-01', :first, 'pay_p1_' || :id, :paid_at),
    (:id, 2, 10033, '2027-03-01', :second, NULL, NULL),
    (:id, 3, 10033, '2027-04-01', :third, NULL, NULL)
"""

COUNT_RELATED: Final = """
SELECT (SELECT count(*) FROM mural_entries), (SELECT count(*) FROM order_tokens), (SELECT count(*) FROM email_outbox)
"""


class Site:
    """O banco como o backend o deixa: conexão aberta, em WAL e sem secure_delete."""

    def __init__(self, path: Path) -> None:
        """Aplica as migrações reais, com um pedido plantado antes da 0003, e planta os outros."""
        self.path: Path = path
        self.connection: sqlite3.Connection = sqlite3.connect(path, isolation_level=None)
        for setting in ("journal_mode = WAL", "wal_autocheckpoint = 0", "foreign_keys = OFF"):
            _ = self.rows(f"PRAGMA {setting}")
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            if migration.name.startswith("0003"):
                _ = self.rows(INSERT_LEGACY_ORDER, {"id": LEGACY, "mark": f"{MARK}{LEGACY}:"})
            script = migration.read_text(encoding="utf-8")
            _ = self.connection.executescript(f"BEGIN IMMEDIATE;\n{script}\nCOMMIT;")
        _ = self.rows("PRAGMA foreign_keys = ON")
        self.plant(PAID, "paid")
        self.plant(CARD, "paid", with_message=False)
        self.plant(PENDING, "pending")
        self.plant(ERASED, "refunded", erased=True)

    def rows(self, sql: str, parameters: dict[str, object] | None = None) -> list[tuple[object, ...]]:
        """Lê tudo de uma consulta."""
        return cast("list[tuple[object, ...]]", self.connection.execute(sql, parameters or {}).fetchall())

    def plant(self, order_id: str, status: str, *, with_message: bool = True, erased: bool = False) -> None:
        """Cria um pedido completo, com a marca em cada dado pessoal."""
        mark = f"{MARK}{order_id}:"
        message = with_message and not erased
        _ = self.rows(
            INSERT_ORDER,
            {
                "id": order_id,
                "status": status,
                "tier": "gold" if with_message else "none",
                "nickname": f"{mark}apelido" if message else None,
                "message": f"{mark}recado" if message else None,
                "payer_name": None if erased else f"{mark}nome",
                "payer_email": None if erased else f"{mark}email",
                "pix": None if erased else f"{mark}pix",
                "pix_expires_at": None if erased else "2027-02-02T12:00:00+00:00",
                "fingerprint": "" if erased else f"{mark}assinatura",
                "paid_at": None if status == "pending" else "2027-02-01T12:05:00+00:00",
                "anonymized_at": "2027-03-01T12:00:00+00:00" if erased else None,
            },
        )
        for statement in INSERT_RELATED:
            _ = self.rows(statement, {"id": order_id, "mark": mark})

    def plant_pix_automatic(self, status: str, auth_status: str, installments: tuple[str, str, str]) -> None:
        """Cria um pedido de Pix Automático em 3x, com a situação dada em cada parcela."""
        mark = f"{MARK}{PIX_AUTOMATIC}:"
        first, second, third = installments
        paid_at = None if status == "pending" else "2027-02-01T12:05:00+00:00"
        order: dict[str, object] = {"id": PIX_AUTOMATIC, "mark": mark}
        _ = self.rows(INSERT_PIX_AUTOMATIC, {**order, "status": status, "auth_status": auth_status, "paid_at": paid_at})
        for statement in INSERT_RELATED:
            _ = self.rows(statement, order)
        _ = self.rows(
            INSERT_INSTALLMENTS,
            {"id": PIX_AUTOMATIC, "first": first, "second": second, "third": third, "paid_at": paid_at},
        )

    def customer_code(self) -> object:
        """O código do cliente no Asaas que ficou no pedido de Pix Automático."""
        return self.rows("SELECT pix_auto_customer_id FROM orders WHERE id = :id", {"id": PIX_AUTOMATIC})[0][0]

    def bytes_on_disk(self) -> bytes:
        """O banco e o -wal, crus."""
        return b"".join(file.read_bytes() for file in (self.path, Path(f"{self.path}-wal")) if file.exists())

    def personal_data_left(self) -> set[str]:
        """Pedidos cuja marca ainda aparece em algum byte do disco."""
        raw = self.bytes_on_disk()
        return {order_id for order_id in (PAID, CARD, PENDING, ERASED, LEGACY) if f"{MARK}{order_id}".encode() in raw}


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    """Banco semeado, com o backend ainda conectado."""
    planted = Site(tmp_path / "nossafase.db")
    with closing(planted.connection):
        yield planted


def run(site: Site, *argv: str, now: datetime = DEADLINE) -> int:
    """Roda a linha de comando no banco do teste."""
    return main(["--db", str(site.path), *argv], now=now)


def test_planted_data_is_on_disk(site: Site) -> None:
    """Sem isto, procurar a marca nos bytes não provaria nada."""
    assert site.personal_data_left() == {PAID, CARD, PENDING, ERASED, LEGACY}
    assert Path(f"{site.path}-wal").stat().st_size > 0


def test_general_purge_waits_for_the_deadline_in_brasilia(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Um minuto antes, recusa. No dia, ou com autorização explícita, apaga."""
    before = site.bytes_on_disk()
    assert run(site, now=DAY_BEFORE) == EXIT_BEFORE_DEADLINE
    assert "a partir de 25/11/2027. Nada foi alterado." in capsys.readouterr().err
    assert site.bytes_on_disk() == before

    assert run(site, "--force-before-deadline", "--include-pending", now=DAY_BEFORE) == EXIT_OK
    assert site.personal_data_left() == set()


def test_dry_run_only_counts(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """A simulação vale antes do prazo, não toca no arquivo e não mostra dado pessoal."""
    before = site.bytes_on_disk()
    assert run(site, "--dry-run", now=DAY_BEFORE) == EXIT_OK
    assert site.bytes_on_disk() == before

    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.splitlines() == [
        "2027-11-25T02:59:00+00:00 lgpd_purge, todos os pedidos: simulação, nada foi alterado",
        "  pedidos com dados pessoais: 3 (pagos: 3)",
        "  recados no mural: 3",
        "  credenciais de acompanhamento: 3",
        "  registros de e-mail: 3",
        "  pedidos anonimizados antes: 1",
        "  pedidos à espera de pagamento, mantidos: 1",
        "O expurgo geral só é liberado a partir de 25/11/2027.",
        "Os pedidos à espera de pagamento ainda têm dados pessoais. Rode de novo quando terminarem.",
    ]


def test_general_purge_leaves_only_pending_orders(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Some até o que a migração 0003 e o próprio site deixaram em páginas livres. O pendente fica, e o código avisa."""
    assert run(site) == EXIT_PENDING
    assert site.personal_data_left() == {PENDING}
    assert Path(f"{site.path}-wal").stat().st_size == 0
    first = site.rows("SELECT id, anonymized_at FROM orders ORDER BY id")

    assert run(site) == EXIT_PENDING
    assert site.rows("SELECT id, anonymized_at FROM orders ORDER BY id") == first
    assert "pedidos com dados pessoais: 0\n" in capsys.readouterr().out

    assert run(site, "--include-pending") == EXIT_OK
    assert site.personal_data_left() == set()
    assert site.rows(COUNT_RELATED) == [(0, 0, 0)]
    # O pedido de devolução fica sem o texto: apagar a linha faria um estorno em andamento ser esquecido.
    refunds = site.rows("SELECT DISTINCT state, reason, comment FROM refund_requests")
    assert refunds == [("awaiting_couple", None, None)]
    assert MARK not in capsys.readouterr().out


def test_single_order_keeps_the_accounting_and_everybody_else(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Atende um convidado antes do prazo. O que sobra do pedido dele não o identifica."""
    assert run(site, "--order", PAID, now=DAY_BEFORE) == EXIT_OK
    output = capsys.readouterr().out
    assert f"pedido {PAID}: dados pessoais apagados" in output
    assert "pedidos com dados pessoais: 1 (pagos: 1)" in output
    assert "mantidos: 0" in output
    assert MARK not in output

    assert PAID not in site.personal_data_left()
    kept = site.rows(
        """
        SELECT o.status, o.gifts_cents, o.immortal_tier, o.immortal_cents, o.gateway_payment_id, o.paid_at,
               o.privacy_version, o.privacy_accepted_at, o.anonymized_at, l.item_name, l.amount_cents
        FROM orders AS o JOIN order_lines AS l ON l.order_id = o.id WHERE o.id = :id
        """,
        {"id": PAID},
    )
    assert kept == [
        (
            "paid",
            32000,
            "gold",
            5000,
            f"pay_{PAID}",
            "2027-02-01T12:05:00+00:00",
            "2026-12-24",
            "2027-02-01T12:00:00+00:00",
            "2027-11-25T02:59:00.000000+00:00",
            "Sofá",
            32000,
        )
    ]
    others = site.rows("SELECT order_id FROM mural_entries ORDER BY order_id")
    assert others == [(CARD,), (PENDING,), (ERASED,)]
    assert site.rows("SELECT payer_name FROM orders WHERE id = :id", {"id": CARD}) == [(f"{MARK}{CARD}:nome",)]
    assert site.rows("PRAGMA integrity_check") == [("ok",)]
    assert site.rows("PRAGMA foreign_key_check") == []


def test_refusals_change_nothing(site: Site, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Cada recusa tem seu código, e o arquivo continua byte a byte igual."""
    before = site.bytes_on_disk()
    assert run(site, "--order", UNKNOWN) == EXIT_ORDER_NOT_FOUND
    assert run(site, "--order", PENDING) == EXIT_PENDING
    assert capsys.readouterr().err.count("Nada foi alterado.") == 2
    with pytest.raises(SystemExit, match="2"):
        _ = run(site, "--order", "nao-e-um-codigo")
    assert site.bytes_on_disk() == before

    missing = tmp_path / "outro.db"
    assert main(["--db", str(missing)], now=DEADLINE) == EXIT_NO_DATABASE
    assert not missing.exists()


def test_failure_in_the_middle_rolls_everything_back(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Uma transação só: o mural, apagado antes do erro, volta junto."""
    _ = site.rows("CREATE TRIGGER stop BEFORE UPDATE ON orders BEGIN SELECT RAISE(ABORT, 'mensagem com dado'); END")
    assert run(site, "--order", PAID) == EXIT_ERROR
    assert capsys.readouterr().err == "lgpd_purge: erro no banco (SQLITE_CONSTRAINT_TRIGGER). Nada foi alterado.\n"
    assert site.rows("SELECT count(*) FROM mural_entries WHERE order_id = :id", {"id": PAID}) == [(1,)]


def test_says_when_the_file_still_has_leftovers(
    site: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Com uma leitura do site presa, o -wal não esvazia. O script avisa, e rodar de novo termina o serviço."""
    monkeypatch.setattr(lgpd_purge, "BUSY_TIMEOUT_MS", 50)
    _ = site.rows("BEGIN")
    _ = site.rows("SELECT count(*) FROM orders")
    assert run(site, "--order", PAID) == EXIT_ERROR
    assert "já saíram das tabelas" in capsys.readouterr().err
    assert PAID in site.personal_data_left()

    _ = site.rows("COMMIT")
    assert run(site, "--order", PAID) == EXIT_OK
    assert PAID not in site.personal_data_left()


def test_wal_is_truncated_before_vacuum_even_when_vacuum_fails(
    site: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Se o VACUUM falhar por falta de memória, o -wal já foi truncado antes dele e não retém PII."""
    wal = site.path.parent / f"{site.path.name}-wal"
    real_fetch = lgpd_purge.fetch

    def fail_vacuum(
        connection: sqlite3.Connection, sql: str, parameters: dict[str, object] | None = None
    ) -> list[tuple[object, ...]]:
        if sql == "VACUUM":
            message = "out of memory"
            raise sqlite3.OperationalError(message)
        return real_fetch(connection, sql, parameters)

    monkeypatch.setattr(lgpd_purge, "fetch", fail_vacuum)
    assert run(site, "--order", PAID) == EXIT_ERROR
    assert "já saíram das tabelas" in capsys.readouterr().err
    assert wal.read_bytes() == b""


@pytest.mark.parametrize("missing", ["0003", "0007"])
def test_old_schema_is_explained(missing: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Banco de antes de uma migração de que o expurgo depende: a mensagem diz qual falta, e nada muda."""
    path = tmp_path / "antigo.db"
    with closing(sqlite3.connect(path)) as connection:
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            if migration.name < missing:
                _ = connection.executescript(migration.read_text(encoding="utf-8"))
    before = path.read_bytes()
    assert main(["--db", str(path)], now=DEADLINE) == EXIT_ERROR
    assert f"não tem a migração {missing}." in capsys.readouterr().err
    assert path.read_bytes() == before


def test_runs_from_standard_input_with_the_standard_library(site: Site) -> None:
    """Do jeito documentado: python lê o script pela entrada padrão. O -I e o -S tiram os pacotes instalados."""
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-", "--db", str(site.path), "--order", PAID],
        input=SCRIPT.read_text(encoding="utf-8"),
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=60,
    )
    assert (result.returncode, result.stderr) == (EXIT_OK, "")
    assert "dados pessoais apagados" in result.stdout
    assert PAID not in site.personal_data_left()


def test_single_two_cards_order_purge_retains_order_cards(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Expurgar um pedido em dois cartões apaga os dados pessoais e preserva valores e códigos em order_cards."""
    order_id = "0198a5b2-6666-7000-8000-000000000006"
    mark = f"{MARK}{order_id}:"
    _ = site.rows(
        """
        INSERT INTO orders (
            id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method,
            installments, payer_name, payer_email, gateway_payment_id, idempotency_key, fingerprint, created_at,
            paid_at, privacy_version, privacy_accepted_at
        ) VALUES (
            :id, 'paid', 'created', :mark || 'apelido', :mark || 'recado', 'common', 32000, 100, 'two_cards',
            1, :mark || 'nome', :mark || 'email', 'pay_card_1', 'chave-' || :id, :mark || 'assinatura',
            '2027-02-01T12:00:00+00:00', '2027-02-01T12:05:00+00:00', '2026-12-28', '2027-02-01T12:00:00+00:00'
        )
        """,
        {"id": order_id, "mark": mark},
    )
    for statement in INSERT_RELATED:
        _ = site.rows(statement, {"id": order_id, "mark": mark})
    _ = site.rows(
        """
        INSERT INTO order_cards (order_id, position, amount_cents, installments, payment_id, installment_id)
        VALUES (:id, 1, 20000, 1, 'pay_card_1', NULL), (:id, 2, 12100, 3, 'pay_card_2', 'ins_card_2')
        """,
        {"id": order_id},
    )
    assert f"{MARK}{order_id}".encode() in site.bytes_on_disk()

    assert run(site, "--order", order_id, now=DAY_BEFORE) == EXIT_OK
    assert MARK not in capsys.readouterr().out
    assert f"{MARK}{order_id}".encode() not in site.bytes_on_disk()

    erased = site.rows(
        "SELECT payer_name, payer_email, nickname, message, fingerprint, anonymized_at FROM orders WHERE id = :id",
        {"id": order_id},
    )
    assert erased == [(None, None, None, None, "", "2027-11-25T02:59:00.000000+00:00")]
    cards = site.rows(
        "SELECT position, amount_cents, installments, payment_id, installment_id FROM order_cards "
        "WHERE order_id = :id ORDER BY position",
        {"id": order_id},
    )
    assert cards == [(1, 20000, 1, "pay_card_1", None), (2, 12100, 3, "pay_card_2", "ins_card_2")]
    assert site.rows("PRAGMA integrity_check") == [("ok",)]
    assert site.rows("PRAGMA foreign_key_check") == []


def test_single_boleto_order_purge_clears_boleto_codes(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Expurgar um pedido de boleto limpa linha digitável, código de barras e vencimento das tabelas e do disco."""
    order_id = "0198a5b2-7777-7000-8000-000000000007"
    mark = f"{MARK}{order_id}:"
    line = "46191110000000000000000000000000198765000032100"
    barcode = "46191987650000321001110000000000000000000000"
    _ = site.rows(
        """
        INSERT INTO orders (
            id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method,
            installments, payer_name, payer_email, gateway_payment_id, boleto_line, boleto_barcode, boleto_due_date,
            idempotency_key, fingerprint, created_at, privacy_version, privacy_accepted_at
        ) VALUES (
            :id, 'expired', 'created', :mark || 'apelido', :mark || 'recado', 'common', 32000, 100, 'boleto',
            1, :mark || 'nome', :mark || 'email', 'pay_boleto_1', :line, :barcode, '2027-02-08',
            'chave-' || :id, :mark || 'assinatura', '2027-02-01T12:00:00+00:00',
            '2026-12-28', '2027-02-01T12:00:00+00:00'
        )
        """,
        {"id": order_id, "mark": mark, "line": line, "barcode": barcode},
    )
    for statement in INSERT_RELATED:
        _ = site.rows(statement, {"id": order_id, "mark": mark})
    before = site.bytes_on_disk()
    for needle in (f"{MARK}{order_id}", line, barcode):
        assert needle.encode() in before

    assert run(site, "--order", order_id, now=DAY_BEFORE) == EXIT_OK
    assert MARK not in capsys.readouterr().out
    after = site.bytes_on_disk()
    for needle in (f"{MARK}{order_id}", line, barcode):
        assert needle.encode() not in after

    erased = site.rows(
        """
        SELECT status, method, gifts_cents, gateway_payment_id, boleto_line, boleto_barcode, boleto_due_date,
               payer_name, payer_email, anonymized_at
        FROM orders WHERE id = :id
        """,
        {"id": order_id},
    )
    assert erased == [
        (
            "expired",
            "boleto",
            32000,
            "pay_boleto_1",
            None,
            None,
            None,
            None,
            None,
            "2027-11-25T02:59:00.000000+00:00",
        )
    ]
    assert site.rows("PRAGMA integrity_check") == [("ok",)]
    assert site.rows("PRAGMA foreign_key_check") == []


def test_pix_automatic_purge_keeps_the_installments(site: Site, capsys: pytest.CaptureFixture[str]) -> None:
    """Saem os dados pessoais e o QR Code. Ficam a autorização, o cronograma e, para cobrar o resto, o cliente."""
    site.plant_pix_automatic("paid", "active", ("paid", "scheduled", "scheduled"))
    assert run(site, "--order", PIX_AUTOMATIC, now=DAY_BEFORE) == EXIT_OK
    assert MARK not in capsys.readouterr().out
    assert f"{MARK}{PIX_AUTOMATIC}".encode() not in site.bytes_on_disk()

    kept = site.rows(
        """
        SELECT payer_name, payer_email, pix_qr_code, pix_copy_paste, pix_expires_at, pix_auto_customer_id,
               pix_auto_auth_id, pix_auto_status, pix_auto_first_cents, pix_auto_installment_cents
        FROM orders WHERE id = :id
        """,
        {"id": PIX_AUTOMATIC},
    )
    assert kept == [(None, None, None, None, None, CUSTOMER, f"auth_{PIX_AUTOMATIC}", "active", 10034, 10033)]
    installments = site.rows(
        "SELECT number, amount_cents, due_date, status FROM order_installments WHERE order_id = :id ORDER BY number",
        {"id": PIX_AUTOMATIC},
    )
    assert installments == [
        (1, 10034, "2027-02-01", "paid"),
        (2, 10033, "2027-03-01", "scheduled"),
        (3, 10033, "2027-04-01", "scheduled"),
    ]
    assert site.rows("PRAGMA integrity_check") == [("ok",)]
    assert site.rows("PRAGMA foreign_key_check") == []


@pytest.mark.parametrize(
    ("status", "auth_status", "installments"),
    [
        pytest.param("paid", "active", ("paid", "paid", "created"), id="todas-as-parcelas-criadas"),
        pytest.param("paid", "cancelled", ("paid", "scheduled", "scheduled"), id="autorizacao-encerrada"),
        pytest.param("refunded", "active", ("refunded", "scheduled", "scheduled"), id="pedido-devolvido"),
        pytest.param("pending", "created", ("created", "scheduled", "scheduled"), id="nunca-pago"),
    ],
)
def test_customer_code_goes_when_there_is_nothing_left_to_charge(
    site: Site, status: str, auth_status: str, installments: tuple[str, str, str]
) -> None:
    """Falta uma das três condições (pago, ativo e parcela por criar): o código sai, também dos bytes."""
    site.plant_pix_automatic(status, auth_status, installments)
    assert CUSTOMER.encode() in site.bytes_on_disk()
    assert run(site, "--include-pending") == EXIT_OK
    assert site.customer_code() is None
    assert CUSTOMER.encode() not in site.bytes_on_disk()


@pytest.mark.parametrize("scope", [(), ("--order", PIX_AUTOMATIC)], ids=["geral", "um-pedido"])
def test_customer_code_kept_before_goes_in_a_later_run(site: Site, scope: tuple[str, ...]) -> None:
    """O pedido já anonimizado perde o código assim que a última parcela é criada. A data do expurgo não muda."""
    site.plant_pix_automatic("paid", "active", ("paid", "paid", "scheduled"))
    assert run(site, "--order", PIX_AUTOMATIC, now=DAY_BEFORE) == EXIT_OK
    assert site.customer_code() == CUSTOMER

    _ = site.rows("UPDATE order_installments SET status = 'created' WHERE status = 'scheduled'")
    assert run(site, "--include-pending", *scope) == EXIT_OK
    assert site.customer_code() is None
    assert CUSTOMER.encode() not in site.bytes_on_disk()
    erased_at = site.rows("SELECT anonymized_at FROM orders WHERE id = :id", {"id": PIX_AUTOMATIC})
    assert erased_at == [("2027-11-25T02:59:00.000000+00:00",)]
