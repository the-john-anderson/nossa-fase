"""Formatos do Asaas. Campos que não usamos são ignorados: a API deles cresce sem aviso."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, WithJsonSchema

from app.infra.payments.dates import SAO_PAULO


class _AsaasModel(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)


def _to_utc(value: datetime) -> datetime:
    """As datas vêm como "AAAA-MM-DD HH:MM:SS", sem fuso, no horário de São Paulo."""
    try:
        return (value if value.tzinfo else value.replace(tzinfo=SAO_PAULO)).astimezone(UTC)
    except OverflowError as exc:
        message = "data fora do intervalo"
        raise ValueError(message) from exc


def _optional_to_utc(value: datetime | None) -> datetime | None:
    return None if value is None else _to_utc(value)


# O PostgreSQL não guarda o caractere nulo em texto.
_NO_NUL = r"^[^\x00]*$"
ExternalId = Annotated[str, Field(min_length=1, max_length=200, pattern=_NO_NUL)]


def _blank_to_none(value: str | None) -> str | None:
    return value or None


# Vazio, ele casaria com qualquer pedido que também o tivesse vazio.
ConciliationId = Annotated[
    str | None, Field(alias="conciliationIdentifier", max_length=200, pattern=_NO_NUL), AfterValidator(_blank_to_none)
]


class AsaasCustomer(_AsaasModel):
    id: ExternalId


class AsaasCustomerList(_AsaasModel):
    data: tuple[AsaasCustomer, ...]


class AsaasPayment(_AsaasModel):
    id: ExternalId
    installment: ExternalId | None = None
    deleted: bool = False
    status: str = ""
    # Só o boleto usa, e lá a data é conferida: um formato novo não pode tornar ilegível a resposta de uma cobrança.
    due_date: Annotated[str | None, Field(alias="dueDate")] = None


class AsaasPaymentList(_AsaasModel):
    # Obrigatório: uma resposta sem a lista não pode ser lida como "nenhuma cobrança".
    data: tuple[AsaasPayment, ...]


class AsaasPixQrCode(_AsaasModel):
    # Vai para o banco: o tamanho é o de um QR Code com muita folga, e não o que o gateway quiser mandar.
    encoded_image: Annotated[str, Field(alias="encodedImage", min_length=1, max_length=256 * 1024, pattern=_NO_NUL)]
    payload: Annotated[str, Field(min_length=1, max_length=4096, pattern=_NO_NUL)]
    expiration_date: Annotated[datetime, Field(alias="expirationDate"), AfterValidator(_to_utc)]


class AsaasBoleto(_AsaasModel):
    identification_field: Annotated[str, Field(alias="identificationField", max_length=200, pattern=_NO_NUL)]
    bar_code: Annotated[str, Field(alias="barCode", max_length=200, pattern=_NO_NUL)]


class AsaasPixAutoImmediateQrCode(_AsaasModel):
    conciliation_identifier: ConciliationId = None
    expiration_date: Annotated[datetime | None, Field(alias="expirationDate"), AfterValidator(_optional_to_utc)] = None
    expiration_seconds: Annotated[int | None, Field(alias="expirationSeconds")] = None


class AsaasPixAutoAuthorization(_AsaasModel):
    id: ExternalId
    status: str = ""
    contract_id: Annotated[str | None, Field(alias="contractId")] = None
    customer_id: Annotated[ExternalId | None, Field(alias="customerId")] = None
    start_date: Annotated[str | None, Field(alias="startDate")] = None
    finish_date: Annotated[str | None, Field(alias="finishDate")] = None
    payload: Annotated[str | None, Field(max_length=4096, pattern=_NO_NUL)] = None
    encoded_image: Annotated[str | None, Field(alias="encodedImage", max_length=256 * 1024, pattern=_NO_NUL)] = None
    immediate_qr_code: Annotated[AsaasPixAutoImmediateQrCode | None, Field(alias="immediateQrCode")] = None
    cancellation_reason: Annotated[str | None, Field(alias="cancellationReason", pattern=_NO_NUL)] = None


class AsaasPixAutoAuthorizationList(_AsaasModel):
    data: tuple[AsaasPixAutoAuthorization, ...]


class AsaasError(_AsaasModel):
    code: str = ""
    # Pode repetir dados do pagador: serve para reconhecer a recusa do banco e nunca vai para o log.
    description: Annotated[str | None, Field(repr=False)] = None


class AsaasErrorList(_AsaasModel):
    errors: tuple[AsaasError, ...] = ()


class AsaasWebhookPayment(_AsaasModel):
    id: ExternalId | None = None
    installment: ExternalId | None = None
    customer: ExternalId | None = None
    external_reference: Annotated[str | None, Field(alias="externalReference")] = None
    # O Pydantic lê o número do JSON pelo texto mais curto, então 370.10 vira Decimal("370.1") sem erro binário.
    value: Annotated[
        Decimal | None, Field(allow_inf_nan=False), WithJsonSchema({"type": ["number", "null"]}, mode="validation")
    ] = None


class AsaasWebhookImmediateQrCode(_AsaasModel):
    conciliation_identifier: ConciliationId = None


class AsaasWebhookAuthorization(_AsaasModel):
    id: ExternalId | None = None
    status: str | None = None
    contract_id: Annotated[str | None, Field(alias="contractId")] = None
    customer_id: Annotated[ExternalId | None, Field(alias="customerId")] = None
    cancellation_reason: Annotated[str | None, Field(alias="cancellationReason", pattern=_NO_NUL)] = None
    immediate_qr_code: Annotated[AsaasWebhookImmediateQrCode | None, Field(alias="immediateQrCode")] = None


class AsaasWebhookPaymentInstruction(_AsaasModel):
    id: ExternalId | None = None
    status: str | None = None
    payment_id: Annotated[ExternalId | None, Field(alias="paymentId")] = None
    due_date: Annotated[str | None, Field(alias="dueDate")] = None
    authorization: AsaasWebhookAuthorization | ExternalId | None = None


class AsaasWebhook(_AsaasModel):
    id: ExternalId
    event: Annotated[str, Field(min_length=1, max_length=100, pattern=_NO_NUL)]
    payment: AsaasWebhookPayment | None = None
    authorization: AsaasWebhookAuthorization | None = None
    payment_instruction: Annotated[AsaasWebhookPaymentInstruction | None, Field(alias="paymentInstruction")] = None
