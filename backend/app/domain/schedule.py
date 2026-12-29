"""Datas do calendário de São Paulo para o cronograma do Pix Automático."""

import calendar
from datetime import date, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

SAO_PAULO: Final = ZoneInfo("America/Sao_Paulo")
# 7 dias corridos têm sempre de 3 a 5 dias úteis: dentro das janelas do Asaas (2-10 úteis) e do BCB (2-10 corridos).
PIX_AUTO_SCHEDULE_LEAD_DAYS: Final = 7
# Com menos que isto até o vencimento o banco do pagador já não aceita agendar o débito.
PIX_AUTO_MIN_LEAD_DAYS: Final = 2
_FINISH_GRACE_DAYS: Final = 10


def today_sao_paulo(now: datetime) -> date:
    return now.astimezone(SAO_PAULO).date()


def add_months(anchor: date, months: int) -> date:
    """Soma meses preservando o dia da âncora; quando o mês alvo é mais curto, ajusta para o último dia dele."""
    month_index = anchor.month - 1 + months
    year = anchor.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(anchor.day, last_day))


def pix_automatic_schedule(now: datetime, count: int) -> tuple[date, ...]:
    """Vencimentos das `count` parcelas no horário de São Paulo: a 1ª hoje, as seguintes mês a mês."""
    today = today_sao_paulo(now)
    return tuple(add_months(today, offset) for offset in range(count))


def pix_automatic_finish_date(last_due_date: date) -> date:
    """Calcula a data limite da autorização no Asaas com folga depois da última parcela."""
    return last_due_date + timedelta(days=_FINISH_GRACE_DAYS)
