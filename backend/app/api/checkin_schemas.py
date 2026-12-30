"""Modelos de resposta da API HTTP para gestão de PINs e check-in offline."""

from app.domain.checkin import CheckinPin
from app.domain.models import DomainModel


class AdminCheckinPinsView(DomainModel):
    pins: tuple[CheckinPin, ...]
