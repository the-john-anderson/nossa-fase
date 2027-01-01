"""Cobrança pela API do Asaas (Pix, boleto e cartão).

A regra que manda aqui: só é seguro cobrar de novo quando se sabe que nada foi cobrado. Falha antes de enviar a
cobrança, 4xx e recusa são seguras; tempo esgotado, resposta ilegível e 5xx na criação da cobrança são ambíguos.

Com dois cartões, a criação só reserva os valores, e reserva não é cobrança: uma falha ali deixa o pedido sem nada
cobrado. O dinheiro só sai em `capture_cards`, que roda depois. Se um dos cartões falhar, `undo_cards` devolve o outro.
"""

import asyncio
import logging
import re
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

import httpx
from pydantic import BaseModel, SecretStr, TypeAdapter, ValidationError

from app.domain.errors import (
    PayerRejectedError,
    PaymentAmbiguousError,
    PaymentDeclinedError,
    PaymentUnavailableError,
    RefundRefusedError,
)
from app.domain.models import (
    CARD_METHODS,
    Billing,
    Boleto,
    Card,
    CardPayment,
    Charge,
    Order,
    OrderCard,
    OrderId,
    OrderInstallment,
    OrderOrigin,
    Payer,
    PaymentCapabilities,
    PaymentEventKind,
    PaymentMethod,
    PixAutoAuthStatus,
    PixAutomaticCharge,
    PixAutomaticPayment,
    PixCode,
    TwoCardsPayment,
)
from app.infra.json_body import encode_json
from app.infra.payments.asaas_schemas import (
    AsaasBoleto,
    AsaasCustomer,
    AsaasCustomerList,
    AsaasErrorList,
    AsaasPayment,
    AsaasPaymentList,
    AsaasPixAutoAuthorization,
    AsaasPixAutoAuthorizationList,
    AsaasPixQrCode,
)
from app.infra.payments.dates import boleto_due_date, iso_date, pix_due_date
from app.infra.payments.messages import two_cards_declined

if TYPE_CHECKING:
    from collections.abc import Mapping
    from decimal import Decimal

    from app.domain.models import OrderCommand
    from app.infra.config import SplitRule

logger = logging.getLogger(__name__)

type JsonBody = dict[str, object]

_USER_AGENT: Final = "nossa-fase/1.0"
# Quem paga lê isto na fatura do Asaas e no aplicativo do banco.
_DESCRIPTIONS: Final = {
    OrderOrigin.SHOP: "Presente de casamento - John & Laila",
    OrderOrigin.QUADRO: "Presente de casamento — Quadro dos Apoiadores (John & Laila)",
}
# Prazos da chamada inteira: os limites do httpx recomeçam a cada pedaço recebido. A soma dos dois (cliente e
# cobrança) precisa ficar abaixo do proxy_read_timeout do nginx.
_DEFAULT_SECONDS: Final = 15.0
# A documentação pede pelo menos 60 s: a autorização do cartão é síncrona.
_CARD_SECONDS: Final = 70.0
_CONNECT_SECONDS: Final = 5.0
_BAD_PAYER: Final = "O banco não aceitou os dados do pagador. Confira nome, CPF e e-mail."

# Nestas falhas a requisição nem chegou a sair.
_NOT_SENT: Final = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
# O TimeoutError é o prazo da chamada inteira: o pedido pode ter chegado, então ele nunca conta como não enviado.
_NO_ANSWER: Final = (httpx.RequestError, TimeoutError)
_PAYER_ERROR: Final = re.compile(r"cpf_?cnpj|email|name", re.IGNORECASE)
_CARD_ERROR: Final = re.compile(
    r"card|ccv|holder|cpf_?cnpj|postal_?code|phone|address_?number|email|not_?authori[sz]ed|refused|denied",
    re.IGNORECASE,
)
# A recusa do banco vem com um código que o Asaas usa para muita coisa; só o texto diz que foi ela.
_GENERIC_CODE: Final = "invalid_action"
_BANK_REFUSAL: Final = re.compile(r"transa[çc][ãa]o n[ãa]o autorizada", re.IGNORECASE)
# Logo depois da cobrança o Asaas recusa o estorno com este mesmo código genérico, mas basta esperar.
_TOO_SOON: Final = re.compile(r"alguns instantes", re.IGNORECASE)
_BILLING_TYPES: Final = {PaymentMethod.PIX: "PIX", PaymentMethod.BOLETO: "BOLETO"}
# 5 dias úteis depois do vencimento: quem paga no último dia às vezes só aparece depois, e um feriado o empurra.
_BOLETO_DAYS_AFTER_DUE: Final = 5
# Nestes estados o dinheiro já voltou ou está voltando.
_REFUND_STARTED: Final = frozenset({"REFUNDED", "REFUND_REQUESTED", "REFUND_IN_PROGRESS"})
_RESERVED: Final = "AUTHORIZED"
_IN_RISK_ANALYSIS: Final = "AWAITING_RISK_ANALYSIS"
_CAPTURED: Final = frozenset({"CONFIRMED", "RECEIVED"})
_INSTALLMENT_OUTCOMES: Final = {
    "CONFIRMED": PaymentEventKind.PAID,
    "RECEIVED": PaymentEventKind.PAID,
    "OVERDUE": PaymentEventKind.EXPIRED,
    "REFUNDED": PaymentEventKind.REFUNDED,
}
# O limite do cartão está preso, mas nada foi cobrado.
_HELD: Final = frozenset({_RESERVED, _IN_RISK_ANALYSIS})
_RETRYABLE: Final = frozenset({HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS})
# Mais que as 21 parcelas de uma compra: a lista inteira vem em uma página.
_PAGE: Final = "100"
_SAFE_CODE: Final = re.compile(r"[A-Za-z_.]{1,64}")
_PIX_AUTO_QR_SECONDS: Final = 86400
_PIX_AUTO_STATUS: Final = {
    "CREATED": PixAutoAuthStatus.CREATED,
    "ACTIVE": PixAutoAuthStatus.ACTIVE,
    "CANCELLED": PixAutoAuthStatus.CANCELLED,
    "REFUSED": PixAutoAuthStatus.REFUSED,
    "EXPIRED": PixAutoAuthStatus.EXPIRED,
}
_PIX_AUTO_ENDED: Final = frozenset({PixAutoAuthStatus.CANCELLED, PixAutoAuthStatus.REFUSED, PixAutoAuthStatus.EXPIRED})

_customers: TypeAdapter[AsaasCustomer] = TypeAdapter(AsaasCustomer)
_customer_lists: TypeAdapter[AsaasCustomerList] = TypeAdapter(AsaasCustomerList)
_payments: TypeAdapter[AsaasPayment] = TypeAdapter(AsaasPayment)
_payment_lists: TypeAdapter[AsaasPaymentList] = TypeAdapter(AsaasPaymentList)
_qr_codes: TypeAdapter[AsaasPixQrCode] = TypeAdapter(AsaasPixQrCode)
_boletos: TypeAdapter[AsaasBoleto] = TypeAdapter(AsaasBoleto)
_pix_auto_auths: TypeAdapter[AsaasPixAutoAuthorization] = TypeAdapter(AsaasPixAutoAuthorization)
_pix_auto_lists: TypeAdapter[AsaasPixAutoAuthorizationList] = TypeAdapter(AsaasPixAutoAuthorizationList)
_errors: TypeAdapter[AsaasErrorList] = TypeAdapter(AsaasErrorList)


class AsaasPaymentGateway:
    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: SecretStr,
        capabilities: PaymentCapabilities,
        split: tuple[SplitRule, ...] = (),
    ) -> None:
        self._client: httpx.AsyncClient = client
        self._base_url: str = base_url
        self._api_key: SecretStr = api_key
        self._capabilities: PaymentCapabilities = capabilities
        self._split: tuple[SplitRule, ...] = split

    @property
    def capabilities(self) -> PaymentCapabilities:
        return self._capabilities

    async def create_charge(self, order: Order, command: OrderCommand, *, client_ip: str) -> Charge:
        customer_id = await self._create_customer(order.id, command.payer)
        if isinstance(command.payment, TwoCardsPayment):
            return await self._reserve_cards(order, command.payer, command.payment, customer_id, client_ip)
        if isinstance(command.payment, PixAutomaticPayment):
            return await self._create_pix_automatic(order, customer_id)
        body = self._payment_body(
            customer_id, order, reference=str(order.id), value=order.total, installments=order.installments
        )
        if isinstance(command.payment, CardPayment):
            body |= _card_body(command.payer, command.payment.card, command.payment.billing, client_ip)
        return await self._to_charge(order, await self._create_payment(body, order.method))

    async def find_charge(self, order: Order) -> Charge | None:
        if order.method is PaymentMethod.PIX_AUTOMATIC:
            return await self._find_pix_automatic(order)
        payments = await self._find_payments(str(order.id))
        return await self._to_charge(order, payments[0]) if payments else None

    async def capture_cards(self, order: Order) -> bool:
        # Os dois antes de cobrar qualquer um: se um já se perdeu ou está em análise, o outro nem chega a ser cobrado.
        found = [(_payment_id(card), await self._read_status(_payment_id(card))) for card in order.cards]
        lost = [status for _, status in found if status not in _HELD | _CAPTURED]
        if lost:
            _log_failure("capture", f"status {_safe(lost[0])}")
            return False
        if any(status == _IN_RISK_ANALYSIS for _, status in found):
            raise PaymentUnavailableError(charge_possible=True)
        for payment_id, status in found:
            if status == _RESERVED and not await self._capture(payment_id):
                return False
        return True

    async def undo_cards(self, order: Order) -> None:
        found = [(card, await self._read_status(_payment_id(card))) for card in order.cards]
        # Primeiro as reservas: se uma falhar em soltar, nenhum dinheiro voltou ainda.
        for states in (_HELD, _CAPTURED):
            for card, status in found:
                if status in states:
                    await self._refund_or_wait(_payment_id(card), card.installment_id)

    async def release_cards(self, order: Order) -> None:
        for card in order.cards:
            payments = await self._find_payments(_card_reference(order.id, card.position))
            # As parcelas de uma reserva são soltas de uma vez.
            reserved = {payment.installment or payment.id: payment for payment in payments if _is_reserved(payment)}
            for payment in reserved.values():
                await self._refund_or_wait(payment.id, payment.installment)

    async def refund(self, order: Order) -> None:
        if order.cards:
            for card in order.cards:
                payment_id = _payment_id(card)
                if await self._read_status(payment_id) not in _REFUND_STARTED:
                    await self._request_refund(_refund_path(payment_id, card.installment_id))
            return
        # Consulta antes de cada tentativa: a anterior pode ter dado certo sem que a resposta chegasse.
        payments = await self._find_payments(str(order.id))
        # As parcelas de uma compra têm o mesmo parcelamento. Mais de uma compra é caso para uma pessoa olhar.
        purchases = {payment.installment or payment.id for payment in payments}
        if len(purchases) != 1:
            _log_failure("refund", f"{len(purchases)} purchases")
            reason = "unexpected_charges"
            raise RefundRefusedError(reason)
        if all(payment.status in _REFUND_STARTED for payment in payments):
            return
        await self._request_refund(_refund_path(payments[0].id, payments[0].installment))

    async def create_pix_automatic_installment(self, order: Order, installment: OrderInstallment) -> str:
        plan = order.pix_automatic
        if plan is None or plan.customer_id is None or plan.authorization_id is None:
            raise PaymentUnavailableError
        reference = f"{order.id}/p{installment.number}"
        existing = await self._find_payments(reference)
        if existing:
            return existing[0].id
        body: JsonBody = {
            "customer": plan.customer_id,
            "billingType": "PIX",
            "value": installment.amount,
            "dueDate": installment.due_date.isoformat(),
            "externalReference": reference,
            "description": f"Presente Nossa Fase ({installment.number}/{order.installments})",
            "pixAutomaticAuthorizationId": plan.authorization_id,
        }
        try:
            response = await self._post("/v3/payments", body, _DEFAULT_SECONDS)
        except _NO_ANSWER as exc:
            _log_failure("pix_auto_installment", type(exc).__name__)
            raise PaymentUnavailableError(charge_possible=True) from exc
        if not response.is_success:
            _log_failure("pix_auto_installment", f"{response.status_code} {_error_codes(response)}")
            is_refused = response.is_client_error and response.status_code not in _RETRYABLE
            raise PaymentUnavailableError(charge_possible=not is_refused)
        payment = _parse(_payments, response)
        if payment is None:
            _log_failure("pix_auto_installment", "unreadable_response")
            raise PaymentUnavailableError(charge_possible=True)
        return payment.id

    async def find_installment_outcome(self, payment_id: str) -> PaymentEventKind | None:
        payment = _parse(_payments, await self._read(f"/v3/payments/{payment_id}", None))
        if payment is None:
            _log_failure("pix_auto_outcome", "unreadable_response")
            raise PaymentUnavailableError(charge_possible=True)
        if payment.deleted:
            return PaymentEventKind.EXPIRED
        return _INSTALLMENT_OUTCOMES.get(payment.status)

    async def cancel_pix_automatic(self, authorization_id: str) -> None:
        try:
            async with asyncio.timeout(_DEFAULT_SECONDS):
                response = await self._client.delete(
                    f"{self._base_url}/v3/pix/automatic/authorizations/{authorization_id}",
                    headers=self._headers(),
                    timeout=_limits(_DEFAULT_SECONDS),
                )
        except _NO_ANSWER as exc:
            _log_failure("pix_auto_cancel", type(exc).__name__)
            raise PaymentUnavailableError(charge_possible=True) from exc
        if response.is_success or response.status_code == HTTPStatus.NOT_FOUND:
            return
        _log_failure("pix_auto_cancel", f"{response.status_code} {_error_codes(response)}")
        # O texto do erro não garante que ela acabou: só a consulta garante que nada mais será debitado.
        is_refused = response.status_code == HTTPStatus.BAD_REQUEST
        if is_refused and _auth_status(await self._read_authorization(authorization_id)) in _PIX_AUTO_ENDED:
            return
        raise PaymentUnavailableError(charge_possible=True)

    async def _create_pix_automatic(self, order: Order, customer_id: str) -> Charge:
        plan = order.pix_automatic
        if plan is None:
            raise PaymentUnavailableError
        body: JsonBody = {
            "customerId": customer_id,
            "frequency": "MONTHLY",
            "contractId": order.id.hex,
            "startDate": plan.start_date.isoformat(),
            "finishDate": plan.finish_date.isoformat(),
            "value": plan.installment_amount,
            "description": f"Presente Nossa Fase ({order.installments}x)",
            "paymentCreationMode": "MANUAL",
            "retryPolicy": "NOT_ALLOWED",
            "immediateQrCode": {
                "originalValue": plan.first_amount,
                "expirationSeconds": _PIX_AUTO_QR_SECONDS,
                "description": f"Parcela 1/{order.installments} - Nossa Fase",
            },
        }
        try:
            response = await self._post("/v3/pix/automatic/authorizations", body, _DEFAULT_SECONDS)
        except _NOT_SENT as exc:
            _log_failure("pix_auto", type(exc).__name__)
            raise PaymentUnavailableError from exc
        except _NO_ANSWER as exc:
            _log_failure("pix_auto", type(exc).__name__)
            raise PaymentAmbiguousError from exc
        if not response.is_success:
            raise _pix_auto_error(response)
        auth = _parse(_pix_auto_auths, response)
        if auth is None:
            _log_failure("pix_auto", "unreadable_response")
            raise PaymentAmbiguousError
        return _to_pix_automatic_charge(order, auth, customer_id=customer_id)

    async def _find_pix_automatic(self, order: Order) -> Charge | None:
        plan = order.pix_automatic
        auth_id = plan.authorization_id if plan is not None else None
        if auth_id is None:
            auth_id = await self._search_authorization(order)
        if auth_id is None:
            return None
        customer_id = plan.customer_id if plan is not None else None
        return _to_pix_automatic_charge(order, await self._read_authorization(auth_id), customer_id=customer_id)

    async def _search_authorization(self, order: Order) -> str | None:
        """Procura a autorização cuja resposta se perdeu. Não há busca pela referência: só passando pelo cliente."""
        found = _parse(
            _customer_lists, await self._read("/v3/customers", {"externalReference": str(order.id), "limit": _PAGE})
        )
        if found is None:
            _log_failure("pix_auto_search", "unreadable_response")
            raise PaymentUnavailableError(charge_possible=True)
        candidates: list[AsaasPixAutoAuthorization] = []
        for customer in found.data:
            listed = _parse(
                _pix_auto_lists,
                await self._read("/v3/pix/automatic/authorizations", {"customerId": customer.id, "limit": _PAGE}),
            )
            if listed is None:
                _log_failure("pix_auto_search", "unreadable_response")
                raise PaymentUnavailableError(charge_possible=True)
            candidates += [auth for auth in listed.data if auth.contract_id == order.id.hex]
        # Uma já encerrada só interessa se não houver outra.
        candidates.sort(key=lambda auth: _auth_status(auth) in _PIX_AUTO_ENDED)
        return candidates[0].id if candidates else None

    async def _read_authorization(self, authorization_id: str) -> AsaasPixAutoAuthorization:
        response = await self._read(f"/v3/pix/automatic/authorizations/{authorization_id}", None)
        auth = _parse(_pix_auto_auths, response)
        if auth is None:
            _log_failure("pix_auto", "unreadable_response")
            raise PaymentUnavailableError(charge_possible=True)
        return auth

    async def _reserve_cards(
        self, order: Order, payer: Payer, payment: TwoCardsPayment, customer_id: str, client_ip: str
    ) -> Charge:
        bodies = [
            self._payment_body(
                customer_id,
                order,
                reference=_card_reference(order.id, card.position),
                value=card.amount,
                installments=card.installments,
            )
            | _card_body(payer, share.card, payment.billing, client_ip)
            | {"authorizeOnly": True}
            for card, share in zip(order.cards, payment.cards, strict=True)
        ]
        # Ao mesmo tempo: uma depois da outra não caberia no prazo do nginx.
        results = await asyncio.gather(*(self._reserve(body, order.method) for body in bodies))
        first, second = (isinstance(result, PaymentDeclinedError) for result in results)
        if first or second:
            raise PaymentDeclinedError(two_cards_declined(first=first, second=second))
        reserved = tuple(
            card.model_copy(update={"payment_id": result.id, "installment_id": result.installment})
            for card, result in zip(order.cards, results, strict=True)
            if isinstance(result, AsaasPayment)
        )
        if len(reserved) != len(order.cards):
            raise PaymentUnavailableError
        return Charge(payment_id=_payment_id(reserved[0]), installment_id=reserved[0].installment_id, cards=reserved)

    async def _reserve(self, body: JsonBody, method: PaymentMethod) -> AsaasPayment | PaymentDeclinedError | None:
        """`None` quando não se sabe se o banco reservou: sem as duas confirmadas, o pedido não vai adiante."""
        try:
            return await self._create_payment(body, method)
        except PaymentDeclinedError as exc:
            return exc
        except PaymentAmbiguousError, PaymentUnavailableError:
            return None

    async def _capture(self, payment_id: str) -> bool:
        """Devolve `False` quando a cobrança deste cartão não vai mais acontecer."""
        try:
            response = await self._post(f"/v3/payments/{payment_id}/captureAuthorizedPayment", {}, _CARD_SECONDS)
        except _NO_ANSWER as exc:
            _log_failure("capture", type(exc).__name__)
            raise PaymentUnavailableError(charge_possible=True) from exc
        # Quem responde se cobrou é a consulta: a captura repetida, por exemplo, devolve erro mesmo tendo dado certo.
        status = await self._read_status(payment_id)
        if status in _CAPTURED:
            return True
        _log_failure("capture", f"{response.status_code} {_error_codes(response)}")
        if response.status_code == HTTPStatus.BAD_REQUEST and status != _IN_RISK_ANALYSIS:
            return False
        raise PaymentUnavailableError(charge_possible=True)

    async def _refund_or_wait(self, payment_id: str, installment_id: str | None) -> None:
        """Aqui desistir não é opção: mesmo a recusa do Asaas vira nova tentativa."""
        try:
            await self._request_refund(_refund_path(payment_id, installment_id))
        except RefundRefusedError as exc:
            raise PaymentUnavailableError(charge_possible=True) from exc

    async def _find_payments(self, reference: str) -> list[AsaasPayment]:
        response = await self._read("/v3/payments", {"externalReference": reference, "limit": _PAGE})
        found = _parse(_payment_lists, response)
        if found is None:
            _log_failure("find", "unreadable_response")
            raise PaymentUnavailableError(charge_possible=True)
        return [payment for payment in found.data if not payment.deleted]

    async def _read_status(self, payment_id: str) -> str:
        payment = _parse(_payments, await self._read(f"/v3/payments/{payment_id}", None))
        if payment is None:
            _log_failure("status", "unreadable_response")
            raise PaymentUnavailableError(charge_possible=True)
        return payment.status

    async def _request_refund(self, path: str) -> None:
        try:
            response = await self._post(path, {}, _CARD_SECONDS)
        except _NO_ANSWER as exc:
            _log_failure("refund", type(exc).__name__)
            raise PaymentUnavailableError(charge_possible=True) from exc
        if response.is_success:
            return
        reason = f"{response.status_code} {_error_codes(response)}"
        _log_failure("refund", reason)
        is_final = response.status_code not in _RETRYABLE and not _has_generic_error(response, _TOO_SOON)
        if response.is_client_error and is_final:
            raise RefundRefusedError(reason)
        raise PaymentUnavailableError(charge_possible=True)

    async def _create_customer(self, order_id: OrderId, payer: Payer) -> str:
        body: JsonBody = {
            "name": payer.full_name,
            "cpfCnpj": payer.cpf.get_secret_value(),
            "email": payer.email,
            "externalReference": str(order_id),
            "notificationDisabled": True,
        }
        try:
            response = await self._post("/v3/customers", body, _DEFAULT_SECONDS)
        except _NO_ANSWER as exc:
            _log_failure("customers", type(exc).__name__)
            raise PaymentUnavailableError from exc
        customer = _parse(_customers, response) if response.is_success else None
        if customer is not None:
            return customer.id
        codes = _error_codes(response)
        _log_failure("customers", f"{response.status_code} {codes}")
        if response.status_code == HTTPStatus.BAD_REQUEST and _PAYER_ERROR.search(codes):
            raise PayerRejectedError(_BAD_PAYER)
        raise PaymentUnavailableError

    async def _create_payment(self, body: JsonBody, method: PaymentMethod) -> AsaasPayment:
        seconds = _CARD_SECONDS if method in CARD_METHODS else _DEFAULT_SECONDS
        try:
            response = await self._post("/v3/payments", body, seconds)
        except _NOT_SENT as exc:
            _log_failure("payments", type(exc).__name__)
            raise PaymentUnavailableError from exc
        except _NO_ANSWER as exc:
            _log_failure("payments", type(exc).__name__)
            raise PaymentAmbiguousError from exc
        if not response.is_success:
            raise _payment_error(response, method)
        payment = _parse(_payments, response)
        if payment is None:
            _log_failure("payments", "unreadable_response")
            raise PaymentAmbiguousError
        return payment

    def _payment_body(
        self, customer_id: str, order: Order, *, reference: str, value: Decimal, installments: int
    ) -> JsonBody:
        now = datetime.now(UTC)
        body: JsonBody = {
            "customer": customer_id,
            "billingType": _BILLING_TYPES.get(order.method, "CREDIT_CARD"),
            # No cartão a cobrança é imediata seja qual for a data; amanhã evita recusa por data passada à meia-noite.
            "dueDate": pix_due_date(now).isoformat(),
            "externalReference": reference,
            "description": _DESCRIPTIONS[order.origin],
        }
        if order.method is PaymentMethod.BOLETO:
            body |= {
                "dueDate": boleto_due_date(now).isoformat(),
                "daysAfterDueDateToRegistrationCancellation": _BOLETO_DAYS_AFTER_DUE,
            }
        if installments > 1:
            body |= {"installmentCount": installments, "totalValue": value}
        else:
            body["value"] = value
        if self._split:
            body["split"] = [_split_body(rule, installments) for rule in self._split]
        return body

    async def _to_charge(self, order: Order, payment: AsaasPayment) -> Charge:
        return Charge(
            payment_id=payment.id,
            installment_id=payment.installment,
            pix=await self._fetch_pix(payment.id) if order.method is PaymentMethod.PIX else None,
            boleto=await self._fetch_boleto(payment) if order.method is PaymentMethod.BOLETO else None,
        )

    async def _fetch_boleto(self, payment: AsaasPayment) -> Boleto | None:
        """Como no Pix: sem a linha digitável a cobrança continua valendo, e a linha é buscada de novo depois."""
        try:
            response = await self._read(f"/v3/payments/{payment.id}/identificationField", None)
        except PaymentUnavailableError:
            return None
        if (found := _parse(_boletos, response)) is not None:
            with suppress(ValueError):
                return Boleto(
                    digitable_line=found.identification_field,
                    barcode=found.bar_code,
                    due_date=date.fromisoformat(payment.due_date or ""),
                )
        _log_failure("boleto", "unreadable_response")
        return None

    async def _fetch_pix(self, payment_id: str) -> PixCode | None:
        """Sem QR Code a cobrança continua valendo: o pedido segue pendente e o código é buscado de novo depois."""
        try:
            response = await self._read(f"/v3/payments/{payment_id}/pixQrCode", None)
        except PaymentUnavailableError:
            return None
        qr_code = _parse(_qr_codes, response)
        if qr_code is None:
            _log_failure("pix_qr_code", "unreadable_response")
            return None
        return PixCode(
            qr_code_base64=qr_code.encoded_image, copy_paste=qr_code.payload, expires_at=qr_code.expiration_date
        )

    async def _read(self, path: str, params: Mapping[str, str] | None) -> httpx.Response:
        try:
            async with asyncio.timeout(_DEFAULT_SECONDS):
                response = await self._client.get(
                    self._base_url + path, params=params, headers=self._headers(), timeout=_limits(_DEFAULT_SECONDS)
                )
        except _NO_ANSWER as exc:
            _log_failure("read", type(exc).__name__)
            raise PaymentUnavailableError(charge_possible=True) from exc
        if not response.is_success:
            _log_failure("read", f"{response.status_code} {_error_codes(response)}")
            raise PaymentUnavailableError(charge_possible=True)
        return response

    async def _post(self, path: str, body: JsonBody, seconds: float) -> httpx.Response:
        headers = self._headers() | {"Content-Type": "application/json"}
        async with asyncio.timeout(seconds):
            return await self._client.post(
                self._base_url + path, content=encode_json(body), headers=headers, timeout=_limits(seconds)
            )

    def _headers(self) -> dict[str, str]:
        return {
            "access_token": self._api_key.get_secret_value(),
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
        }


def _limits(seconds: float) -> httpx.Timeout:
    return httpx.Timeout(seconds, connect=_CONNECT_SECONDS)


def _split_body(rule: SplitRule, installments: int) -> JsonBody:
    if rule.fixed_value is not None:
        # No parcelado o Asaas repassa o fixedValue em cada parcela; o totalFixedValue ele divide entre elas.
        return {
            "walletId": rule.wallet_id,
            "totalFixedValue" if installments > 1 else "fixedValue": rule.fixed_value,
        }
    return {"walletId": rule.wallet_id, "percentualValue": rule.percentual_value}


def _card_reference(order_id: OrderId, position: int) -> str:
    """Referência própria para cada cartão: é por ela que a consulta e o webhook sabem de qual dos dois se trata."""
    return f"{order_id}/{position}"


def _payment_id(card: OrderCard) -> str:
    if card.payment_id is None:
        raise PaymentUnavailableError(charge_possible=True)
    return card.payment_id


def _is_reserved(payment: AsaasPayment) -> bool:
    return payment.status in {_RESERVED, _IN_RISK_ANALYSIS}


def _refund_path(payment_id: str, installment_id: str | None) -> str:
    return f"/v3/installments/{installment_id}/refund" if installment_id else f"/v3/payments/{payment_id}/refund"


def _card_body(payer: Payer, card: Card, billing: Billing, client_ip: str) -> JsonBody:
    return {
        "creditCard": {
            "holderName": card.holder_name,
            "number": card.number.get_secret_value(),
            "expiryMonth": card.expiry_month,
            "expiryYear": card.expiry_year,
            "ccv": card.cvv.get_secret_value(),
        },
        "creditCardHolderInfo": {
            "name": payer.full_name,
            "email": payer.email,
            "cpfCnpj": payer.cpf.get_secret_value(),
            "postalCode": billing.postal_code,
            "addressNumber": billing.address_number,
            "phone": payer.phone,
        },
        "remoteIp": client_ip,
    }


def _payment_error(response: httpx.Response, method: PaymentMethod) -> PaymentDeclinedError | PaymentUnavailableError:
    codes = _error_codes(response)
    _log_failure("payments", f"{response.status_code} {codes}")
    is_card_problem = method in CARD_METHODS and (
        _CARD_ERROR.search(codes) or _has_generic_error(response, _BANK_REFUSAL)
    )
    if response.status_code == HTTPStatus.BAD_REQUEST and is_card_problem:
        return PaymentDeclinedError()
    # 4xx quer dizer que nada foi criado, menos o 408; em 5xx e afins a cobrança pode existir.
    is_refused = response.is_client_error and response.status_code != HTTPStatus.REQUEST_TIMEOUT
    return PaymentUnavailableError(charge_possible=not is_refused)


def _pix_auto_error(response: httpx.Response) -> PayerRejectedError | PaymentUnavailableError:
    codes = _error_codes(response)
    _log_failure("pix_auto", f"{response.status_code} {codes}")
    if response.status_code == HTTPStatus.BAD_REQUEST and _PAYER_ERROR.search(codes):
        return PayerRejectedError(_BAD_PAYER)
    is_refused = response.is_client_error and response.status_code != HTTPStatus.REQUEST_TIMEOUT
    return PaymentUnavailableError(charge_possible=not is_refused)


def _to_pix_automatic_charge(order: Order, auth: AsaasPixAutoAuthorization, *, customer_id: str | None) -> Charge:
    immediate = auth.immediate_qr_code
    pix = None
    if auth.encoded_image and auth.payload:
        seconds = immediate.expiration_seconds if immediate and immediate.expiration_seconds else _PIX_AUTO_QR_SECONDS
        expires_at = (
            immediate.expiration_date
            if immediate is not None and immediate.expiration_date is not None
            else datetime.now(UTC) + timedelta(seconds=seconds)
        )
        pix = PixCode(qr_code_base64=auth.encoded_image, copy_paste=auth.payload, expires_at=expires_at)
    plan = order.pix_automatic
    default_start = plan.start_date if plan is not None else pix_due_date(datetime.now(UTC))
    start_date = iso_date(auth.start_date) or default_start
    finish_date = iso_date(auth.finish_date) or (plan.finish_date if plan is not None else start_date)
    return Charge(
        payment_id=auth.id,
        pix=pix,
        pix_automatic=PixAutomaticCharge(
            authorization_id=auth.id,
            conciliation_id=immediate.conciliation_identifier if immediate else None,
            customer_id=auth.customer_id or customer_id,
            start_date=start_date,
            finish_date=finish_date,
            status=_auth_status(auth),
        ),
    )


def _auth_status(auth: AsaasPixAutoAuthorization) -> PixAutoAuthStatus:
    return _PIX_AUTO_STATUS.get(auth.status.upper(), PixAutoAuthStatus.CREATED)


def _has_generic_error(response: httpx.Response, text: re.Pattern[str]) -> bool:
    parsed = _parse(_errors, response)
    return parsed is not None and any(
        error.code == _GENERIC_CODE and text.search(error.description or "") for error in parsed.errors
    )


def _safe(code: str) -> str:
    return code if _SAFE_CODE.fullmatch(code) else "unknown"


def _error_codes(response: httpx.Response) -> str:
    """Só os códigos: a descrição pode repetir dados do pagador."""
    parsed = _parse(_errors, response)
    codes = [error.code for error in parsed.errors if _SAFE_CODE.fullmatch(error.code)] if parsed else []
    return ",".join(codes) or "unknown"


def _parse[M: BaseModel](adapter: TypeAdapter[M], response: httpx.Response) -> M | None:
    try:
        return adapter.validate_json(response.content)
    except ValidationError:
        return None


def _log_failure(operation: str, reason: str) -> None:
    logger.error("asaas_request_failed", extra={"operation": operation, "reason": reason})
