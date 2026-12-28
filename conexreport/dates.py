"""Conversión de fechas de Xero (``/Date(ms)/`` e ISO 8601)."""

import re
from datetime import datetime, timezone

_DATE_RE = re.compile(r'/Date\((-?\d+)')

def parse_xero_date(date_string) -> datetime | None:
    """Convierte /Date(ms)/ o ISO → datetime con tz UTC."""
    if not date_string:
        return None
    s = str(date_string)
    try:
        if s.startswith('/Date('):
            m = _DATE_RE.search(s)
            if not m:
                return None
            ms = int(m.group(1))
            return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
        clean = s.split('T')[0]
        return datetime.strptime(clean, "%Y-%m-%d").replace(
            hour=12, tzinfo=timezone.utc
        )
    except Exception:
        return None

def format_date_str(date_obj) -> str:
    """Formatea date/string a MM/DD/YYYY."""
    if not date_obj:
        return ""
    if isinstance(date_obj, str):
        date_obj = parse_xero_date(date_obj)
    if not date_obj:
        return ""
    return date_obj.strftime("%m/%d/%Y")
