"""Normalize the documented precision of dates without imputing missing parts."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

DATE_FIELDS = {
    "inicio_incidente": "Inicio del incidente",
    "fin_incidente": "Fin del incidente",
    "publicacion": "Publicación del reporte",
    "actualizacion_fuente": "Actualización de la fuente",
    "recepcion_soc": "Recepción en el SOC",
}
LIMA = ZoneInfo("America/Lima")


def vcdb_date(parts: object) -> str | None:
    if not isinstance(parts, dict):
        return None
    year, month, day = (parts.get(key) for key in ("year", "month", "day"))
    if type(year) is not int or not 1 <= year <= 9999:
        return None
    if month in (None, 0):
        return f"{year:04}"
    if type(month) is not int or not 1 <= month <= 12:
        return None
    if day in (None, 0):
        return f"{year:04}-{month:02}"
    try:
        return date(year, month, day).isoformat()
    except (TypeError, ValueError):
        return None


def csv_date(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        if len(text) == 10:
            return (datetime.strptime(text, "%d.%m.%Y").date() if "." in text else date.fromisoformat(text)).isoformat()
    except ValueError:
        pass
    return None


def reception_date(value: object) -> str | None:
    try:
        event = datetime.fromisoformat(value) if isinstance(value, str) else value
        if isinstance(event, datetime) and event.utcoffset() is not None:
            return event.astimezone(LIMA).date().isoformat()
    except ValueError:
        pass
    return None
