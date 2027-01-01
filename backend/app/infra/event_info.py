from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from app.domain.guests import EventInfo

if TYPE_CHECKING:
    from pathlib import Path

_adapter: TypeAdapter[EventInfo] = TypeAdapter(EventInfo)


def load_event_info(path: Path) -> EventInfo:
    """Valida os dados privados do evento na inicialização: arquivo inválido impede o app de subir."""
    return _adapter.validate_json(path.read_bytes())
