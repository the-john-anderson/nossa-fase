from datetime import UTC, date, datetime, time, timedelta
from typing import Final

from app.domain.schedule import SAO_PAULO

__all__ = ["SAO_PAULO", "boleto_due_date", "end_of_day_utc", "iso_date", "pix_due_date"]

_BOLETO_TERM: Final = timedelta(days=3)
_SATURDAY: Final = 5


def pix_due_date(now: datetime) -> date:
    """Amanhã no fuso de São Paulo."""
    return now.astimezone(SAO_PAULO).date() + timedelta(days=1)


def boleto_due_date(now: datetime) -> date:
    """Daqui a três dias no fuso de São Paulo. No fim de semana não há banco, então passa para a segunda-feira."""
    due = now.astimezone(SAO_PAULO).date() + _BOLETO_TERM
    while due.weekday() >= _SATURDAY:
        due += timedelta(days=1)
    return due


def end_of_day_utc(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), tzinfo=SAO_PAULO).astimezone(UTC)


def iso_date(value: str | None) -> date | None:
    """Uma data em formato inesperado conta como ausente: ela não pode tornar ilegível o resto da resposta."""
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None
