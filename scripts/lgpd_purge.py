# Copyright 2026 John e Laila
# /// script
# requires-python = ">=3.13"
# dependencies = ["psycopg[binary]==3.3.11"]
# ///
"""Apaga os dados pessoais dos pedidos: os de um convidado (LGPD, art. 18) ou todos, no fim do prazo (arts. 15 e 16).

Só usa a biblioteca padrão e o psycopg e chega pela entrada padrão, então roda no container do backend, que é somente
leitura. No servidor, na pasta do projeto, com o site no ar:

    docker compose exec -T backend python - --dry-run < scripts/lgpd_purge.py
    docker compose exec -T backend python - < scripts/lgpd_purge.py
    docker compose exec -T backend python - --order CODIGO-DO-PEDIDO < scripts/lgpd_purge.py

O banco é o da variável NOSSAFASE_DATABASE_URL, que o container já tem. Não há opção para ele: a senha apareceria na
lista de processos.

Saem: nome, e-mail, telefone (base de compradores), apelido, recado, nome no quadro, código Pix, boleto, código do
cliente no Asaas, assinatura do envio, entrada no mural, credencial de acompanhamento, fila de e-mails e motivo e
comentário da devolução.
Ficam: presentes, valores, o valor de cada cartão, as parcelas do Pix Automático, datas, aceite, situação da devolução e
códigos da cobrança e da autorização no Asaas. É a mesma regra do botão "Apagar dados pessoais" do painel, e vale também
para pedidos que nunca foram pagos: sem dado pessoal, a linha que sobra só leva a alguém dentro da conta do Asaas.

Uma exceção: o código do cliente fica enquanto um Pix Automático pago e ativo ainda tiver parcela por criar, porque sem
ele não dá para cobrá-la. O site o apaga sozinho depois da última, e rodar este script de novo também.

Tudo acontece em uma transação só, com os pedidos travados: ou sai tudo, ou nada muda, e um pagamento que chegue no meio
espera. As colunas pessoais não entram nas amostras do planejador (`STATISTICS 0`); as versões antigas das linhas somem
com o autovacuum (docs/DEPLOY.md mostra como adiantar), e as cópias dos backups, com o fim da retenção deles na Azure.

Rodar de novo é seguro. A saída não traz dado pessoal nem a senha do banco e pode ser guardada como registro do que foi
feito.

Códigos de saída:
    0  feito, simulado ou nada a apagar
    1  erro no banco (a mensagem diz o que aconteceu com os dados)
    2  argumento inválido
    3  banco inacessível, sem a variável ou sem as tabelas do site
    4  expurgo geral antes do prazo, sem --force-before-deadline
    5  pedido não encontrado
    6  há pedido à espera de pagamento: com --order, nada mudou; no expurgo geral, só ele ficou de fora
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Final, LiteralString
from uuid import UUID

import psycopg
from psycopg import IsolationLevel, errors
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import class_row

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

# 180 dias depois da festa de 29/05/2027. É a data que /privacidade promete (frontend/src/app/core/legal/legal.ts).
RETENTION_DEADLINE: Final = date(2027, 11, 25)
# Horário de Brasília, sem horário de verão.
BRASILIA: Final = timezone(timedelta(hours=-3))
EARLY_NOTICE: Final = f"O expurgo geral só é liberado a partir de {RETENTION_DEADLINE:%d/%m/%Y}."

URL_VARIABLE: Final = "NOSSAFASE_DATABASE_URL"
# O que vier na URL vale mais.
CONNECTION_DEFAULTS: Final = {"application_name": "lgpd_purge", "connect_timeout": 10}
# Menos que os 5 s do site: se os dois disputarem um pedido, quem desiste é o expurgo, e não um pagamento.
LOCK_TIMEOUT: Final = "4s"
# Cada comando leva milissegundos. A folga é para um banco lento.
STATEMENT_TIMEOUT: Final = "60s"
# Se o script morrer no meio, o banco solta os pedidos sem esperar a rede notar.
IDLE_TIMEOUT: Final = "30s"

EXIT_OK: Final = 0
EXIT_ERROR: Final = 1
EXIT_NO_DATABASE: Final = 3
EXIT_BEFORE_DEADLINE: Final = 4
EXIT_ORDER_NOT_FOUND: Final = 5
EXIT_PENDING: Final = 6

STATUS_LABELS: Final = {
    "paid": "pagos",
    "declined": "recusados",
    "expired": "expirados",
    "refunded": "estornados",
    "pending": "à espera de pagamento",
}

SET_LIMITS: Final = """
SELECT set_config('lock_timeout', %(lock)s, true), set_config('statement_timeout', %(statement)s, true),
       set_config('idle_in_transaction_session_timeout', %(idle)s, true)
"""
# Sem filtrar por situação: o filtro valeria para antes da espera pela trava, e um pedido pago nesse tempo escaparia.
SELECT_ORDERS: Final = """
SELECT id, status, anonymized_at IS NOT NULL AS is_erased, payer_email
FROM orders
WHERE %(order_id)s::uuid IS NULL OR id = %(order_id)s
ORDER BY id
"""
COUNT_RELATED: Final = """
SELECT
    (SELECT count(*) FROM mural_entries WHERE order_id = ANY(%(ids)s)) AS mural_entries,
    (SELECT count(*) FROM order_tokens WHERE order_id = ANY(%(ids)s)) AS order_tokens,
    (SELECT count(*) FROM email_outbox WHERE order_id = ANY(%(ids)s)) AS emails,
    (SELECT count(*) FROM buyers
     WHERE (%(order_id)s::uuid IS NULL OR email_normalized = ANY(%(emails)s))
       AND NOT EXISTS (
           SELECT 1 FROM orders
           WHERE lower(payer_email) = buyers.email_normalized AND NOT (id = ANY(%(ids)s))
       )) AS buyers,
    (SELECT count(*) FROM guest_families WHERE %(order_id)s::uuid IS NULL) AS guest_families,
    (SELECT count(*) FROM checkin_events WHERE %(order_id)s::uuid IS NULL) AS checkin_events,
    (SELECT count(*) FROM checkin_pins WHERE %(order_id)s::uuid IS NULL) AS checkin_pins
"""
ERASE: Final = (
    "DELETE FROM mural_entries WHERE order_id = ANY(%(ids)s)",
    "DELETE FROM order_tokens WHERE order_id = ANY(%(ids)s)",
    "DELETE FROM email_outbox WHERE order_id = ANY(%(ids)s)",
    # A linha fica: um estorno em andamento não pode ser esquecido.
    "UPDATE refund_requests SET reason = NULL, comment = NULL WHERE order_id = ANY(%(ids)s)",
    """
    UPDATE orders
    SET payer_name = NULL, payer_email = NULL, nickname = NULL, message = NULL, frame_name = NULL, fingerprint = '',
        pix_qr_code = NULL, pix_copy_paste = NULL, pix_expires_at = NULL,
        boleto_line = NULL, boleto_barcode = NULL, boleto_due_date = NULL, anonymized_at = %(now)s
    WHERE anonymized_at IS NULL AND id = ANY(%(ids)s)
    """,
    # O comprador some quando não resta outro pedido identificado do mesmo e-mail; no expurgo geral, também os órfãos.
    """
    DELETE FROM buyers
    WHERE (%(order_id)s::uuid IS NULL OR email_normalized = ANY(%(emails)s))
      AND NOT EXISTS (SELECT 1 FROM orders WHERE lower(payer_email) = buyers.email_normalized)
    """,
    # No expurgo geral (180 dias após a festa), saem também o check-in, os PINs e a lista de convidados.
    "DELETE FROM checkin_events WHERE %(order_id)s::uuid IS NULL",
    "DELETE FROM checkin_pins WHERE %(order_id)s::uuid IS NULL",
    "DELETE FROM guest_families WHERE %(order_id)s::uuid IS NULL",
    # Também nos anonimizados antes: o código só fica enquanto houver parcela a criar com ele.
    """
    UPDATE pix_automatic_plans AS plan
    SET customer_id = NULL
    FROM orders
    WHERE orders.id = plan.order_id AND plan.customer_id IS NOT NULL AND plan.order_id = ANY(%(ids)s)
      AND NOT (
          orders.status = 'paid' AND plan.status = 'active'
          AND EXISTS (
              SELECT 1 FROM pix_automatic_installments AS installment
              WHERE installment.order_id = plan.order_id AND installment.status = 'scheduled'
          )
      )
    """,
)


class PurgeError(Exception):
    """Falha prevista, com mensagem sem dado pessoal nem senha."""

    def __init__(self, message: str, exit_code: int = EXIT_ERROR) -> None:
        """Guarda o código de saída junto da mensagem."""
        super().__init__(message)
        self.exit_code: int = exit_code


class Arguments(argparse.Namespace):
    """Argumentos da linha de comando, com tipos."""

    order: UUID | None = None
    dry_run: bool = False
    force_before_deadline: bool = False
    include_pending: bool = False


@dataclass(frozen=True, slots=True)
class Order:
    """O que decide se um pedido entra no expurgo."""

    id: UUID
    status: str
    is_erased: bool
    payer_email: str | None


@dataclass(frozen=True, slots=True)
class Related:
    """Quantas linhas ligadas aos pedidos saem inteiras."""

    mural_entries: int
    order_tokens: int
    emails: int
    buyers: int
    guest_families: int
    checkin_events: int
    checkin_pins: int


@dataclass(frozen=True, slots=True)
class Report:
    """O que foi apagado, ou seria na simulação. Só contagens."""

    by_status: dict[str, int]
    already_erased: int
    pending_left: int
    related: Related

    def lines(self) -> list[str]:
        """Uma contagem por linha, para ler no terminal e guardar."""
        details = ", ".join(f"{STATUS_LABELS.get(status, status)}: {total}" for status, total in self.by_status.items())
        return [
            f"  pedidos com dados pessoais: {sum(self.by_status.values())}" + (f" ({details})" if details else ""),
            f"  recados no mural: {self.related.mural_entries}",
            f"  credenciais de acompanhamento: {self.related.order_tokens}",
            f"  registros de e-mail: {self.related.emails}",
            f"  compradores: {self.related.buyers}",
            f"  famílias convidadas: {self.related.guest_families}",
            f"  eventos de check-in: {self.related.checkin_events}",
            f"  PINs de check-in: {self.related.checkin_pins}",
            f"  pedidos anonimizados antes: {self.already_erased}",
            f"  pedidos à espera de pagamento, mantidos: {self.pending_left}",
        ]


def error_name(exc: psycopg.Error) -> str:
    """Só nomes e códigos: a mensagem de um comando recusado pode repetir a linha inteira, com nome e e-mail."""
    parts = (type(exc).__name__, exc.sqlstate, exc.diag.table_name, exc.diag.constraint_name)
    return " ".join(part for part in parts if part)


def translate(exc: psycopg.Error) -> PurgeError:
    """Diz o que fazer com um erro que veio antes do COMMIT, quando nada mudou ainda."""
    match exc:
        case errors.LockNotAvailable():
            return PurgeError(
                f"Um dos pedidos está em uso há mais de {LOCK_TIMEOUT}. Nada foi alterado. "
                "Rode de novo em um minuto. Se repetir, feche as outras sessões abertas no banco."
            )
        case errors.QueryCanceled():
            return PurgeError(
                f"O banco demorou mais de {STATEMENT_TIMEOUT} em um comando. Nada foi alterado. "
                "Rode de novo quando ele estiver menos ocupado."
            )
        case errors.UndefinedTable() | errors.UndefinedColumn():
            return PurgeError(
                "O banco não tem as tabelas que este script conhece. Suba antes a versão atual do site. "
                "Nada foi alterado.",
                EXIT_NO_DATABASE,
            )
        case _:
            return PurgeError(f"erro no banco ({error_name(exc)}). Nada foi alterado.")


def connection_string() -> str:
    """Lê o endereço do banco na variável de ambiente e o completa com os padrões do script."""
    url = os.environ.get(URL_VARIABLE)
    if not url:
        message = f"Falta a variável {URL_VARIABLE}, que o container do backend já tem. Nada foi alterado."
        raise PurgeError(message, EXIT_NO_DATABASE)
    message = (
        f"{URL_VARIABLE} não é uma URL do PostgreSQL. Na senha, troque os caracteres especiais: %40 no lugar de @. "
        "Nada foi alterado."
    )
    try:
        given = conninfo_to_dict(url)
    except psycopg.ProgrammingError:
        raise PurgeError(message, EXIT_NO_DATABASE) from None
    # Com um "@" ou uma "/" soltos, o resto da senha vira endereço, e o erro da conexão o mostraria.
    if any("@" in str(value) for name, value in given.items() if name not in {"user", "password"}):
        raise PurgeError(message, EXIT_NO_DATABASE)
    return make_conninfo("", **(CONNECTION_DEFAULTS | given))


def connect() -> psycopg.Connection:
    """Abre a conexão. O motivo de uma falha pode aparecer: ele traz endereço e usuário, mas não a senha."""
    conninfo = connection_string()
    try:
        return psycopg.connect(conninfo)
    except psycopg.Error as exc:
        message = f"Sem acesso ao banco. Nada foi alterado. {' '.join(str(exc).split())}"
        raise PurgeError(message, EXIT_NO_DATABASE) from None


def commit(connection: psycopg.Connection) -> None:
    """Confirma. Só aqui uma falha deixa dúvida: a resposta pode se perder depois de o banco gravar."""
    try:
        connection.commit()
    except psycopg.Error as exc:
        message = (
            f"A confirmação falhou ({error_name(exc)}), e não dá para saber se os dados saíram. "
            "Rode o mesmo comando de novo."
        )
        raise PurgeError(message) from None


def fetch[T](
    connection: psycopg.Connection, kind: type[T], sql: LiteralString, parameters: Mapping[str, object]
) -> list[T]:
    """Lê cada linha como um objeto, pelos nomes das colunas."""
    return connection.cursor(row_factory=class_row(kind)).execute(sql, parameters).fetchall()


def find_orders(connection: psycopg.Connection, args: Arguments) -> list[Order]:
    """Busca os pedidos e os trava, do menor código para o maior. A simulação não trava nenhum.

    A trava pode demorar, e nesse tempo chegam pedidos novos: a busca se repete até não achar mais nenhum.
    """
    sql = SELECT_ORDERS if args.dry_run else f"{SELECT_ORDERS} FOR UPDATE"
    found: list[Order] = []
    while (latest := fetch(connection, Order, sql, {"order_id": args.order})) != found:
        found = latest
    return found


def select_reached(args: Arguments, found: list[Order]) -> list[Order]:
    """Separa os que o expurgo alcança. Os já anonimizados entram, para que nada ligado a eles sobre."""
    reached = [order for order in found if args.include_pending or order.status != "pending" or order.is_erased]
    if args.order is not None and not reached:
        if found:
            message = (
                "Este pedido ainda espera pagamento. Nada foi alterado. "
                "Tente de novo quando ele for pago, recusado ou vencer."
            )
            raise PurgeError(message, EXIT_PENDING)
        message = "Pedido não encontrado. Nada foi alterado. Confira o código."
        raise PurgeError(message, EXIT_ORDER_NOT_FOUND)
    return reached


def erase(connection: psycopg.Connection, args: Arguments, moment: datetime) -> Report:
    """Trava, conta e apaga, sem confirmar.

    A simulação conta e só pede ao banco o plano de cada comando: se faltar uma coluna ou permissão, ela já acusa.
    """
    connection.read_only = args.dry_run
    # READ COMMITTED: cada comando vê também o que foi gravado durante a espera pelas travas.
    connection.isolation_level = IsolationLevel.REPEATABLE_READ if args.dry_run else IsolationLevel.READ_COMMITTED
    limits = {"lock": LOCK_TIMEOUT, "statement": STATEMENT_TIMEOUT, "idle": IDLE_TIMEOUT}
    _ = connection.execute(SET_LIMITS, limits)
    found = find_orders(connection, args)
    reached = select_reached(args, found)
    emails = sorted({order.payer_email.lower() for order in reached if order.payer_email is not None})
    parameters = {"ids": [order.id for order in reached], "order_id": args.order, "emails": emails, "now": moment}
    (related,) = fetch(connection, Related, COUNT_RELATED, parameters)
    for statement in ERASE:
        _ = connection.execute(f"EXPLAIN {statement}" if args.dry_run else statement, parameters)
    return Report(
        by_status=Counter(sorted(order.status for order in reached if not order.is_erased)),
        already_erased=sum(order.is_erased for order in reached),
        pending_left=len(found) - len(reached),
        related=related,
    )


def is_early(args: Arguments, moment: datetime) -> bool:
    """O prazo só limita o expurgo geral: o pedido de um convidado é atendido em qualquer data."""
    return args.order is None and moment.astimezone(BRASILIA).date() < RETENTION_DEADLINE


def purge(args: Arguments, moment: datetime) -> Report:
    """Confere o prazo e faz tudo em uma transação só."""
    if is_early(args, moment) and not args.dry_run and not args.force_before_deadline:
        message = f"{EARLY_NOTICE} Nada foi alterado. Para antecipar, use --force-before-deadline."
        raise PurgeError(message, EXIT_BEFORE_DEADLINE)
    # Fechar a conexão sem COMMIT desfaz tudo.
    with closing(connect()) as connection:
        try:
            report = erase(connection, args, moment)
        except psycopg.Error as exc:
            raise translate(exc) from None
        if not args.dry_run:
            commit(connection)
    return report


def parse_arguments(argv: Sequence[str] | None) -> Arguments:
    """Lê a linha de comando."""
    parser = argparse.ArgumentParser(prog="lgpd_purge.py", description="Apaga os dados pessoais dos pedidos (LGPD).")
    _ = parser.add_argument("--order", type=UUID, metavar="CODIGO", help="só este pedido, em qualquer data")
    _ = parser.add_argument("--dry-run", action="store_true", help="só conta, sem alterar nada")
    _ = parser.add_argument(
        "--force-before-deadline",
        action="store_true",
        help=f"autoriza o expurgo geral antes de {RETENTION_DEADLINE:%d/%m/%Y}",
    )
    _ = parser.add_argument(
        "--include-pending",
        action="store_true",
        help="inclui pedidos à espera de pagamento: só para encerrar o site",
    )
    return parser.parse_args(argv, namespace=Arguments())


def main(argv: Sequence[str] | None = None, now: datetime | None = None) -> int:
    """Executa a linha de comando e devolve o código de saída."""
    args = parse_arguments(argv)
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    try:
        report = purge(args, moment)
    except PurgeError as exc:
        _ = sys.stderr.write(f"lgpd_purge: {exc}\n")
        return exc.exit_code

    scope = "todos os pedidos" if args.order is None else f"pedido {args.order}"
    result = "simulação, nada foi alterado" if args.dry_run else "dados pessoais apagados"
    lines = [f"{moment.isoformat(timespec='seconds')} lgpd_purge, {scope}: {result}", *report.lines()]
    if args.dry_run and is_early(args, moment):
        lines.append(EARLY_NOTICE)
    if report.pending_left:
        lines.append("Os pedidos à espera de pagamento ainda têm dados pessoais. Rode de novo quando terminarem.")
    _ = sys.stdout.write("\n".join(lines) + "\n")
    return EXIT_PENDING if report.pending_left and not args.dry_run else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
