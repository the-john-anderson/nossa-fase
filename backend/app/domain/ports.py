"""Portas que a infraestrutura implementa."""

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence
    from contextlib import AbstractAsyncContextManager
    from datetime import date, datetime, timedelta
    from uuid import UUID

    from app.domain.checkin import (
        CheckinEvent,
        CheckinEventId,
        CheckinPin,
        CheckinPinId,
        CheckinSnapshot,
        CheckinSummary,
        StoredCheckinPin,
        SyncCheckinEventInput,
    )
    from app.domain.guests import (
        CreateGuestFamily,
        CreateGuestMember,
        CreateRsvpRound,
        EventSettings,
        ExportFormat,
        GuestFamily,
        GuestFamilyId,
        GuestListStatus,
        GuestMember,
        GuestMemberId,
        ImportRowError,
        NewFamilyCredentials,
        PromoteBuyer,
        RsvpOutcome,
        RsvpRound,
        RsvpRoundId,
        SpreadsheetGuestRow,
        SubmitRsvp,
        UpdateEventSettings,
        UpdateGuestFamily,
        UpdateGuestMember,
    )
    from app.domain.models import (
        AdminIdentity,
        AdminMuralEntry,
        Buyer,
        BuyerCursor,
        BuyerId,
        BuyerStatusFilter,
        Charge,
        ChargeState,
        DueRefund,
        EmailKind,
        EmailMessage,
        InstallmentStatus,
        MuralEntry,
        MuralEntryId,
        NewAdminSession,
        NewLoginCode,
        NewOrder,
        Order,
        OrderId,
        OrderInstallment,
        OrderStatus,
        OutboxEmail,
        OutboxId,
        PaymentCapabilities,
        PaymentEvent,
        PaymentEventKind,
        PixAutoAuthStatus,
        PlaceOrder,
        RefundRequest,
        Reservation,
        SalesSummary,
        UnconfirmedOrder,
        UpdateBuyer,
    )
    from app.domain.whatsapp import (
        NewWhatsAppMessage,
        WhatsAppMessage,
        WhatsAppMessageCursor,
        WhatsAppMessageId,
        WhatsAppMessageStatus,
        WhatsAppSendRequest,
        WhatsAppSendResult,
    )


class PaymentGateway(Protocol):
    @property
    def capabilities(self) -> PaymentCapabilities: ...

    async def create_charge(self, order: Order, command: PlaceOrder, *, client_ip: str) -> Charge:
        """Cria a cobrança uma única vez. Com dois cartões, só reserva os valores: quem cobra é `capture_cards`.

        Levanta `PaymentDeclinedError` (`PayerRejectedError` se a recusa foi dos dados do pagador, antes da cobrança),
        `PaymentUnavailableError` ou `PaymentAmbiguousError`.
        """
        ...

    async def find_charge(self, order: Order) -> Charge | None:
        """Procura uma cobrança já criada para o pedido, sem nunca criar outra."""
        ...

    async def capture_cards(self, order: Order) -> bool:
        """Cobra as duas reservas de um pedido com dois cartões. Repetir é seguro: parte do que o gateway já fez.

        `True` quando os dois foram cobrados; `False` quando um não vai mais ser cobrado, e então falta `undo_cards`.
        Enquanto não der para afirmar um dos dois, levanta `PaymentUnavailableError`.
        """
        ...

    async def undo_cards(self, order: Order) -> None:
        """Devolve o que `capture_cards` cobrou e solta o que segue reservado. Repetir é seguro.

        Levanta `PaymentUnavailableError` enquanto não terminar.
        """
        ...

    async def release_cards(self, order: Order) -> None:
        """Solta as reservas que sobraram de uma tentativa com dois cartões. Só vale antes de cobrar.

        Levanta `PaymentUnavailableError` se vale tentar depois.
        """
        ...

    async def refund(self, order: Order) -> None:
        """Pede o estorno do valor inteiro. Repetir é seguro: um estorno já pedido conta como aceito.

        Levanta `RefundRefusedError` se não vai adiantar repetir ou `PaymentUnavailableError` se vale tentar depois.
        """
        ...

    async def create_pix_automatic_installment(self, order: Order, installment: OrderInstallment) -> str:
        """Cria (ou reencontra) no gateway a cobrança de uma parcela recorrente do Pix Automático.

        Levanta `PaymentUnavailableError`; com `charge_possible=False`, o gateway recusou e nada foi criado.
        """
        ...

    async def cancel_pix_automatic(self, authorization_id: str) -> None:
        """Cancela a autorização recorrente do Pix Automático no gateway. Repetir é seguro."""
        ...

    async def find_installment_outcome(self, payment_id: str) -> PaymentEventKind | None:
        """O desfecho da cobrança de uma parcela: `PAID`, `REFUNDED` ou `EXPIRED`. `None` se ainda não há.

        Levanta `PaymentUnavailableError` se o gateway não responder.
        """
        ...


class EmailService(Protocol):
    async def send(self, message: EmailMessage) -> None:
        """Envia ou levanta `EmailDeliveryError`."""
        ...


class PaymentEventTransaction(Protocol):
    """Operações de um evento de pagamento, todas na mesma transação."""

    async def record_event(self, event: PaymentEvent, *, received_at: datetime) -> bool:
        """Devolve `False` se o evento já tinha sido registrado."""
        ...

    async def find_order(self, event: PaymentEvent) -> Order | None: ...

    async def mark_card_returned(self, order_id: OrderId, position: int, *, at: datetime) -> bool:
        """Anota que o valor de um dos dois cartões voltou. Devolve se os dois já voltaram."""
        ...

    async def set_pix_automatic_status(
        self, order_id: OrderId, status: PixAutoAuthStatus, *, reason: str | None = None
    ) -> None: ...

    async def link_authorization(
        self, order_id: OrderId, *, authorization_id: str, conciliation_id: str | None, customer_id: str | None
    ) -> None:
        """Guarda os códigos da autorização que valem para o pedido, no lugar dos que houver."""
        ...

    async def mark_installment_paid(
        self, order_id: OrderId, number: int, *, payment_id: str | None, at: datetime
    ) -> None: ...

    async def mark_installment_status(
        self,
        order_id: OrderId,
        number: int,
        status: InstallmentStatus,
        *,
        payment_id: str | None = None,
        instruction_id: str | None = None,
    ) -> None: ...

    async def mark_installment_returned(
        self, order_id: OrderId, number: int, *, payment_id: str | None, at: datetime
    ) -> bool:
        """Anota que uma parcela paga foi devolvida. Devolve se todas as parcelas pagas já voltaram."""
        ...

    async def cancel_scheduled_installments(self, order_id: OrderId) -> None: ...

    async def reschedule_installments(self, order_id: OrderId) -> None:
        """Desfaz `cancel_scheduled_installments`: a autorização vale, afinal."""
        ...

    async def set_status(self, order_id: OrderId, status: OrderStatus, *, paid_at: datetime | None) -> None: ...

    async def publish_mural_entry(self, entry_id: MuralEntryId, order_id: OrderId, *, at: datetime) -> None: ...

    async def remove_mural_entry(self, order_id: OrderId) -> None: ...

    async def enqueue_email(self, email_id: OutboxId, order_id: OrderId, kind: EmailKind, *, at: datetime) -> None: ...


class OrderRepository(Protocol):
    async def reserve(self, new_order: NewOrder) -> Reservation: ...

    async def add_token(self, order_id: OrderId, token_hash: str) -> None: ...

    async def token_hashes(self, order_id: OrderId) -> tuple[str, ...]: ...

    async def get(self, order_id: OrderId) -> Order | None: ...

    async def get_by_key(self, idempotency_key: UUID) -> Order | None: ...

    async def idempotency_key(self, order_id: OrderId) -> UUID | None: ...

    async def get_status(self, order_id: OrderId) -> OrderStatus | None: ...

    async def claim_charge(self, order_id: OrderId) -> bool:
        """Passa de `not_charged` para `in_flight`; `False` se outra requisição já passou."""
        ...

    async def save_charge(self, order_id: OrderId, charge: Charge) -> None:
        """Guarda a cobrança. Se ela traz um boleto, põe na fila o e-mail que o leva ao convidado, dentro do teto."""
        ...

    async def reserved_orders(self, *, limit: int) -> tuple[Order, ...]:
        """Pendentes com os dois cartões reservados, à espera da cobrança ou do fim da devolução."""
        ...

    async def mark_undoing(self, order_id: OrderId) -> None:
        """Grava que a cobrança dos dois cartões será desfeita. Não tem volta."""
        ...

    async def set_charge_state(self, order_id: OrderId, state: ChargeState) -> None: ...

    async def mark_declined(self, order_id: OrderId, *, email: EmailKind | None = None) -> None: ...

    async def unconfirmed_orders(self, *, attempted_before: datetime, limit: int) -> tuple[UnconfirmedOrder, ...]:
        """Pendentes sem cobrança registrada cuja última tentativa de cobrança é anterior ao prazo."""
        ...

    async def delete_unpaid(self, *, created_before: datetime, limit: int) -> int:
        """Apaga os recusados e os vencidos mais antigos que o prazo, com tudo o que é deles. Devolve quantos eram."""
        ...

    async def expire_unconfirmed(self, order_id: OrderId, *, attempted_before: datetime) -> bool:
        """Expira só se o pedido segue pendente, sem cobrança registrada nem tentativa nova; `False` se algo mudou."""
        ...

    async def due_pix_automatic_installments(
        self, *, due_on_or_before: date, now: datetime, limit: int
    ) -> tuple[tuple[Order, OrderInstallment], ...]:
        """Parcelas agendadas de pedidos pagos com autorização ativa cujo vencimento já entrou na janela de envio."""
        ...

    async def mark_installment_created(self, order_id: OrderId, number: int, *, payment_id: str) -> None: ...

    async def unsettled_installments(
        self, *, due_on_or_before: date, now: datetime, limit: int
    ) -> tuple[tuple[Order, OrderInstallment], ...]:
        """Parcelas já cobradas e vencidas de que nenhum aviso contou o desfecho."""
        ...

    async def alert_stuck_installment(self, order_id: OrderId, number: int, *, at: datetime) -> bool:
        """Avisa o casal, uma vez só, de que o prazo chegou e a cobrança ainda não pôde ser criada."""
        ...

    async def postpone_installment(self, order_id: OrderId, number: int, *, next_attempt_at: datetime) -> None: ...

    async def refuse_installment(self, order_id: OrderId, number: int, *, at: datetime) -> bool:
        """Desiste de uma parcela ainda não criada e avisa o casal; `False` se algo mudou nesse meio-tempo."""
        ...

    async def unsettled_authorizations(self, *, before: datetime, limit: int) -> tuple[Order, ...]:
        """Autorizações sem desfecho muito depois do pagamento ou do fim do QR Code: o aviso não chegou."""
        ...

    async def refunded_with_live_authorization(self, *, limit: int) -> tuple[Order, ...]:
        """Pedidos devolvidos cuja autorização ainda permitiria novos débitos."""
        ...

    async def cancel_pix_automatic_order(self, order_id: OrderId, *, reason: str, at: datetime) -> Order | None: ...

    def payment_event_transaction(self) -> AbstractAsyncContextManager[PaymentEventTransaction]: ...


class RefundRepository(Protocol):
    async def open(self, order_id: OrderId, request: RefundRequest) -> bool:
        """Registra e põe os dois avisos na fila; `False` se já havia um ou se o pedido não está pago."""
        ...

    async def due(self, *, now: datetime, limit: int) -> tuple[DueRefund, ...]:
        """Estornos automáticos por pedir e os pedidos há tempo demais sem confirmação."""
        ...

    async def mark_requested(self, order_id: OrderId, *, check_at: datetime) -> None: ...

    async def schedule_retry(self, order_id: OrderId, *, next_attempt_at: datetime) -> None: ...

    async def hand_over(self, order_id: OrderId, *, at: datetime) -> bool:
        """Passa o caso ao casal e põe o aviso na fila; `False` se o estorno já foi confirmado."""
        ...

    async def set_closed(self, order_id: OrderId, *, closed_at: datetime | None) -> None:
        """Encerra, ou reabre com `None`, só o que está com o casal."""
        ...

    async def open_orders(self) -> tuple[Order, ...]:
        """Os mais antigos primeiro: são os que vencem antes."""
        ...

    async def finished_orders(self, *, limit: int) -> tuple[Order, ...]: ...


class MuralRepository(Protocol):
    async def hall_of_fame(self) -> tuple[MuralEntry, ...]:
        """Todos os recados imortais visíveis: quem pagou pelo destaque nunca sai dele por falta de espaço."""
        ...

    async def common_entries(self, *, before: UUID | None, limit: int) -> tuple[MuralEntry, ...]: ...

    async def admin_entries(self, *, before: UUID | None, limit: int) -> tuple[AdminMuralEntry, ...]: ...

    async def set_hidden(self, entry_id: MuralEntryId, *, hidden: bool) -> AdminMuralEntry | None: ...


class AdminRepository(Protocol):
    async def summary(self) -> SalesSummary: ...

    async def list_orders(self, *, before: UUID | None, limit: int) -> tuple[Order, ...]: ...

    async def anonymize_order(self, order_id: OrderId, *, at: datetime) -> Order | None:
        """Apaga os dados pessoais e devolve o pedido como ficou.

        Um pedido `pending` volta intacto, e um já anonimizado conserva o instante original.
        """
        ...


class EmailOutbox(Protocol):
    async def due_emails(self, *, now: datetime, limit: int) -> tuple[OutboxEmail, ...]: ...

    async def is_pending(self, email_id: OutboxId) -> bool:
        """Diz se o e-mail ainda deve sair: não se já saiu, se falhou de vez ou se foi apagado com o pedido."""
        ...

    async def mark_sent(self, email_id: OutboxId, *, at: datetime) -> None: ...

    async def schedule_retry(self, email_id: OutboxId, *, next_attempt_at: datetime) -> None: ...

    async def mark_failed(self, email_id: OutboxId) -> None: ...


class OrderNotifier(Protocol):
    def notify(self, order_id: OrderId) -> None:
        """Acorda quem acompanha o pedido; o estado verdadeiro continua sendo o do banco."""
        ...


class Wakeable(Protocol):
    def wake(self) -> None: ...


class CardBrake(Protocol):
    """Pausa o cartão no site inteiro depois de muitas recusas em pouco tempo."""

    def start(self, client_ip: str, *, cards: int) -> int | None:
        """Reserva uma vaga por cartão. Devolve os segundos de espera se o cartão está pausado, sem reservar."""
        ...

    def finish(self, client_ip: str, *, cards: int, declined: bool) -> bool:
        """Devolve as vagas e conta uma recusa por cartão. `True` se foi isso que acionou a pausa."""
        ...


class EmailComposer(Protocol):
    def compose(self, email: OutboxEmail, order: Order) -> EmailMessage | None:
        """Monta o e-mail na hora do envio; `None` quando não há para quem mandar."""
        ...


class LoginCodeComposer(Protocol):
    def compose_login_code(self, challenge: UUID, email: str, code: str, *, valid_for: timedelta) -> EmailMessage:
        """Monta o e-mail com o código de seis dígitos para entrar no painel."""
        ...


class AdminLoginRepository(Protocol):
    async def recent_activity(self, email: str, *, codes_since: datetime, failures_since: datetime) -> tuple[int, int]:
        """Quantos códigos saíram e quantas tentativas erradas houve nas janelas de proteção."""
        ...

    async def save_code(self, code: NewLoginCode) -> None: ...

    async def exchange_code(
        self, challenge: UUID, *, code_hash: str, session: NewAdminSession, max_attempts: int
    ) -> bool:
        """Confere o código sob trava, conta a tentativa antes e, se bater, consome o código e abre a sessão."""
        ...

    async def find_session(self, token_hash: str, *, now: datetime) -> AdminIdentity | None: ...

    async def revoke_session(self, token_hash: str, *, at: datetime) -> None: ...

    async def forget_old(self, *, codes_before: datetime, sessions_before: datetime) -> None: ...


class BuyerRepository(Protocol):
    async def list_buyers(
        self,
        *,
        before: BuyerCursor | None,
        limit: int,
        query: str | None,
        status: BuyerStatusFilter | None,
    ) -> tuple[Buyer, ...]: ...

    async def update_buyer(self, buyer_id: BuyerId, changes: UpdateBuyer, *, at: datetime) -> Buyer | None: ...

    async def delete_buyer(self, buyer_id: BuyerId) -> bool: ...


class GuestRepository(Protocol):
    async def get_settings(self) -> EventSettings: ...

    async def update_settings(self, changes: UpdateEventSettings, *, at: datetime) -> EventSettings: ...

    async def list_rounds(self) -> tuple[RsvpRound, ...]: ...

    async def get_active_round(self) -> RsvpRound: ...

    async def create_round(self, round_id: RsvpRoundId, command: CreateRsvpRound, *, at: datetime) -> RsvpRound: ...

    async def activate_round(self, round_id: RsvpRoundId) -> RsvpRound | None: ...

    async def list_families(
        self,
        *,
        list_status: GuestListStatus | None = None,
        group_name: str | None = None,
        priority: int | None = None,
        query: str | None = None,
    ) -> tuple[GuestFamily, ...]: ...

    async def get_family(self, family_id: GuestFamilyId) -> GuestFamily | None: ...

    async def get_family_by_invite_code(self, invite_code: str) -> GuestFamily | None: ...

    async def create_family(
        self,
        family_id: GuestFamilyId,
        command: CreateGuestFamily,
        *,
        invite_code: str,
        qr_token: str,
        at: datetime,
    ) -> GuestFamily: ...

    async def update_family(
        self, family_id: GuestFamilyId, changes: UpdateGuestFamily, *, at: datetime
    ) -> GuestFamily | None: ...

    async def promote_family(self, family_id: GuestFamilyId, *, at: datetime) -> GuestFamily | None: ...

    async def delete_family(self, family_id: GuestFamilyId) -> bool: ...

    async def add_member(
        self, family_id: GuestFamilyId, member_id: GuestMemberId, command: CreateGuestMember, *, at: datetime
    ) -> GuestMember | None: ...

    async def update_member(
        self, member_id: GuestMemberId, changes: UpdateGuestMember, *, at: datetime
    ) -> GuestMember | None: ...

    async def delete_member(self, member_id: GuestMemberId) -> bool: ...

    async def submit_rsvp(
        self, family_id: GuestFamilyId, command: SubmitRsvp, *, active_round_id: RsvpRoundId, at: datetime
    ) -> RsvpOutcome | None: ...

    async def promote_buyer(
        self,
        buyer_id: BuyerId,
        credentials: NewFamilyCredentials,
        command: PromoteBuyer,
        *,
        at: datetime,
    ) -> tuple[Buyer, GuestFamily] | None: ...

    async def upsert_imported_rows(
        self, rows: Sequence[SpreadsheetGuestRow], *, at: datetime
    ) -> tuple[int, int, int, int]: ...


class SpreadsheetCodec(Protocol):
    def build_template(self) -> bytes: ...

    def parse(
        self, payload: bytes, *, filename: str | None = None
    ) -> tuple[tuple[SpreadsheetGuestRow, ...], tuple[ImportRowError, ...]]: ...

    def export(self, families: Sequence[GuestFamily], *, fmt: ExportFormat) -> bytes: ...


class QrCodeRenderer(Protocol):
    def render_png(self, payload: str) -> bytes: ...

    def render_svg(self, payload: str) -> bytes: ...


class WhatsAppGateway(Protocol):
    async def send_template(self, request: WhatsAppSendRequest) -> WhatsAppSendResult:
        """Envia o template pela Meta Cloud API ou levanta `WhatsAppDeliveryError`."""
        ...


class WhatsAppRepository(Protocol):
    async def record_message(self, message: NewWhatsAppMessage) -> None: ...

    async def record_send_result(
        self,
        message_id: WhatsAppMessageId,
        *,
        status: WhatsAppMessageStatus,
        meta_message_id: str | None,
        error_detail: str | None,
        at: datetime,
    ) -> None:
        """Tira a mensagem de `queued`. Se um aviso da Meta chegou antes, a situação dele fica."""
        ...

    async def update_status_by_meta_id(
        self,
        meta_message_id: str,
        *,
        message_id: WhatsAppMessageId | None = None,
        status: WhatsAppMessageStatus,
        error_detail: str | None,
        at: datetime,
    ) -> bool: ...

    async def list_messages(
        self,
        *,
        before: WhatsAppMessageCursor | None,
        limit: int,
        family_id: GuestFamilyId | None = None,
        status: WhatsAppMessageStatus | None = None,
    ) -> tuple[WhatsAppMessage, ...]: ...

    async def mark_opt_out_by_phone(self, phones: Sequence[str], *, at: datetime) -> int: ...


class CheckinRepository(Protocol):
    async def create_pin(
        self,
        *,
        pin_id: CheckinPinId,
        pin_hash: str,
        label: str,
        created_by_email: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> CheckinPin: ...

    async def list_pins(self, *, limit: int = 50) -> tuple[CheckinPin, ...]: ...

    async def revoke_pin(self, pin_id: CheckinPinId, *, at: datetime) -> bool: ...

    async def find_active_pin_by_hash(self, pin_hash: str, *, now: datetime) -> StoredCheckinPin | None: ...

    async def find_active_pin_by_id(self, pin_id: CheckinPinId, *, now: datetime) -> StoredCheckinPin | None: ...

    async def build_snapshot(self, *, operator_label: str, now: datetime) -> CheckinSnapshot: ...

    async def sync_events(
        self,
        events: Sequence[SyncCheckinEventInput],
        *,
        operator_label: str,
        since: datetime | None,
        now: datetime,
    ) -> tuple[tuple[CheckinEventId, ...], tuple[CheckinEvent, ...], tuple[GuestMemberId, ...]]: ...

    async def summary(self, *, recent_limit: int = 50) -> CheckinSummary: ...
