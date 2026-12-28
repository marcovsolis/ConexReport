"""Configuración global: endpoints de Xero, scopes y rutas de datos.

Todo lo sensible (client id/secret) llega por variables de entorno; ver `.env.example`."""

import os

from dotenv import load_dotenv

load_dotenv()

#: Carpeta donde se guarda el token OAuth (debe quedar fuera de git).
DATA_DIR = os.environ.get("CONEXREPORT_DATA_DIR", os.path.join(os.getcwd(), "data"))
os.makedirs(DATA_DIR, exist_ok=True)

CONFIG = {
    "API_BASE_URL":        "https://api.xero.com",
    "AUTH_URL":            "https://login.xero.com/identity/connect/authorize",
    "TOKEN_URL":           "https://identity.xero.com/connect/token",
    "REDIRECT_URI":        os.environ.get("XERO_REDIRECT_URI", "http://localhost:8501/"),
    "RETRY_LIMIT":         3,
    "API_SLEEP_DELAY":     0.5,
    "HISTORY_SLEEP_DELAY": 0.15,
    "API_PAGE_SIZE":       100,
    "TOKEN_FILE":          os.path.join(DATA_DIR, "xero_token.json"),
    "STATE_FILE":          os.path.join(DATA_DIR, "oauth_state.txt"),
    # IDs explícitos por endpoint para deduplicación robusta
    "ID_FIELDS": {
        "Invoices":           "InvoiceID",
        "CreditNotes":        "CreditNoteID",
        "Contacts":           "ContactID",
        "RepeatingInvoices":  "RepeatingInvoiceID",
        "Payments":           "PaymentID",
    },
    # Columnas numéricas conocidas para formato Excel
    "NUMERIC_COLS": {
        "Neto Línea", "Monto Imp", "Bruto Línea", "Precio Unit",
        "Cantidad", "Cant.", "Precio Unit.", "Monto Imp.",
        "Bruto Línea", "SubTotal", "Impuesto", "Total", "Pagado/Aplicado",
        "Monto Adeudado", "Current", "< 1 Month", "1 Month", "2 Month",
        "Older", "Monto", "Débito", "Crédito", "YTD Débito", "YTD Crédito",
    },
}


# Scopes granulares (los "broad scopes" accounting.transactions / accounting.reports.read
# dejan de funcionar el 13-sep-2027). Solo lectura.
XERO_SCOPES = " ".join([
    "openid", "profile", "email", "offline_access",
    "accounting.settings.read",
    "accounting.contacts.read",
    "accounting.invoices.read",
    "accounting.reports.trialbalance.read",
    "accounting.reports.profitandloss.read",
])


def get_xero_credentials() -> dict[str, str]:
    """Lee las credenciales de la app de Xero desde el entorno.

    Returns:
        Diccionario con ``client_id`` y ``client_secret`` (cadenas vacías si faltan).
    """
    return {
        "client_id": os.environ.get("XERO_CLIENT_ID", "").strip(),
        "client_secret": os.environ.get("XERO_CLIENT_SECRET", "").strip(),
    }
