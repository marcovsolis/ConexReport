"""Cliente de la API de Xero: OAuth 2.0, refresco de token, reintentos y paginación."""

import base64
import json
import logging
import os
import secrets
import time
from urllib.parse import quote, urlencode

import requests
import streamlit as st

from .config import CONFIG, XERO_SCOPES, get_xero_credentials as load_credentials
from .i18n import t

logger = logging.getLogger(__name__)


def _b64_auth(client_id: str, client_secret: str) -> str:
    return base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()

def load_token() -> dict | None:
    if "token" in st.session_state and st.session_state["token"]:
        return st.session_state["token"]
    if os.path.exists(CONFIG["TOKEN_FILE"]):
        try:
            with open(CONFIG["TOKEN_FILE"]) as f:
                token = json.load(f)
            st.session_state["token"] = token
            return token
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("No se pudo leer el token: %s", e)
    return None

def save_token(token_data: dict):
    try:
        with open(CONFIG["TOKEN_FILE"], 'w') as f:
            json.dump(token_data, f)
        os.chmod(CONFIG["TOKEN_FILE"], 0o600)
    except OSError as e:
        logger.error("No se pudo guardar el token: %s", e)
    st.session_state["token"] = token_data

def get_auth_url(client_id: str) -> str:
    # Generar state aleatorio para protección CSRF
    if "oauth_state" not in st.session_state:
        st.session_state["oauth_state"] = secrets.token_urlsafe(32)
        # Persistir: al volver de Xero, Streamlit crea una sesión nueva.
        with open(CONFIG["STATE_FILE"], "w", encoding="utf-8") as f:
            f.write(st.session_state["oauth_state"])
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CONFIG["REDIRECT_URI"],
        "scope": XERO_SCOPES,
        "state": st.session_state["oauth_state"],
    }
    return f"{CONFIG['AUTH_URL']}?{urlencode(params)}"

def exchange_code(client_id: str, client_secret: str, code: str) -> bool:
    # Limpiar espacios invisibles de las credenciales
    client_id = client_id.strip()
    client_secret = client_secret.strip()
    code = code.strip()

    headers = {
        "Authorization": f"Basic {_b64_auth(client_id, client_secret)}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CONFIG["REDIRECT_URI"],
    }
    try:
        r = requests.post(CONFIG["TOKEN_URL"], headers=headers, data=data, timeout=30)
    except Exception as e:
        logger.error("Error de red en exchange_code: %s", e)
        st.error("Error de red al conectar con Xero.")
        return False

    if r.status_code == 200:
        td = r.json()
        td["expires_at"] = time.time() + td.get("expires_in", 1800)
        save_token(td)
        return True
    logger.error("Error autenticando: %s", r.text[:300])
    st.error(f"Error autenticando con Xero (HTTP {r.status_code}).")
    return False

def refresh_token_if_needed(client_id: str = None, client_secret: str = None, force: bool = False) -> bool:
    token_data = st.session_state.get("token") or load_token()
    if not token_data or not token_data.get("access_token"):
        return False

    creds = load_credentials()
    c_id  = client_id  or creds.get("client_id")
    c_sec = client_secret or creds.get("client_secret")
    if not c_id or not c_sec:
        return False

    # Token aún válido → no hacer nada
    if not force and time.time() < token_data.get("expires_at", 0) - 300:
        return True

    headers = {
        "Authorization": f"Basic {_b64_auth(c_id, c_sec)}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    data = {
        "grant_type": "refresh_token",
        "refresh_token": token_data.get("refresh_token"),
    }
    try:
        r = requests.post(CONFIG["TOKEN_URL"], headers=headers, data=data, timeout=30)
    except Exception:
        return False

    if r.status_code == 200:
        td = r.json()
        td["expires_at"] = time.time() + td.get("expires_in", 1800)
        save_token(td)
        return True

    st.warning(t("session_expired"))
    if os.path.exists(CONFIG["TOKEN_FILE"]):
        os.remove(CONFIG["TOKEN_FILE"])
    st.session_state["token"] = None
    return False

# =====================================================================
# CLIENTE HTTP XERO (con reintentos y auto-refresh)
# =====================================================================
def fetch_api(url: str, tenant_id: str | None, max_retries: int = CONFIG["RETRY_LIMIT"]) -> dict:
    """Realiza GET a la API de Xero con reintentos iterativos y auto-refresh."""
    token_data = st.session_state.get("token") or load_token()

    # Refrescar proactivamente si queda < 60s
    if token_data and time.time() > token_data.get("expires_at", 0) - 60:
        refresh_token_if_needed(force=True)
        token_data = st.session_state.get("token") or load_token()

    if not token_data:
        raise Exception(t("no_token"))

    last_error = None
    for attempt in range(max_retries + 1):
        headers = {"Authorization": f"Bearer {token_data['access_token']}", "Accept": "application/json"}
        if tenant_id:
            headers["Xero-Tenant-Id"] = tenant_id

        try:
            r = requests.get(url, headers=headers, timeout=90)
        except requests.exceptions.RequestException as e:
            last_error = e
            logger.warning("Error de red (intento %d/%d): %s", attempt + 1, max_retries + 1, e)
            if attempt < max_retries:
                time.sleep(5 * (attempt + 1))
                continue
            raise Exception(f"Error de red tras {max_retries + 1} intentos: {e}")

        if r.status_code in (200, 201, 204):
            return r.json() if r.content else {}

        if r.status_code == 401 and attempt < max_retries:
            logger.info("Token expirado, refrescando (intento %d)", attempt + 1)
            if refresh_token_if_needed(force=True):
                token_data = st.session_state.get("token") or load_token()
                continue

        if r.status_code == 429 and attempt < max_retries:
            wait = int(r.headers.get("Retry-After", 10))
            logger.info("Rate limit, esperando %ds (intento %d)", wait, attempt + 1)
            time.sleep(wait)
            continue

        if r.status_code >= 500 and attempt < max_retries:
            logger.warning("Error servidor %d (intento %d)", r.status_code, attempt + 1)
            time.sleep(5 * (attempt + 1))
            continue

        raise Exception(f"API Error {r.status_code}: {r.text[:500]}")

    raise Exception(f"Reintentos agotados. Último error: {last_error}")

# =====================================================================
# PAGINACIÓN GENÉRICA
# =====================================================================
def paginate_endpoint(base_url: str, tenant_id: str, data_key: str, paginated: bool = True) -> list:
    if not paginated:
        return fetch_api(base_url, tenant_id).get(data_key, [])

    id_field  = CONFIG["ID_FIELDS"].get(data_key, data_key.rstrip('s') + "ID")
    sep       = '&' if '?' in base_url else '?'
    page      = 1
    all_items = []
    seen_ids  = set()

    while True:
        url = f"{base_url}{sep}page={page}"
        try:
            items = fetch_api(url, tenant_id).get(data_key, [])
        except Exception as e:
            if "404" in str(e) and page > 1:
                break
            raise

        added = 0
        for item in items:
            item_id = item.get(id_field)
            if item_id:
                if item_id not in seen_ids:
                    seen_ids.add(item_id)
                    all_items.append(item)
                    added += 1
            else:
                all_items.append(item)
                added += 1

        if added == 0 or len(items) < CONFIG["API_PAGE_SIZE"]:
            break
        page += 1
        time.sleep(CONFIG["API_SLEEP_DELAY"])

    return all_items

# =====================================================================
# DATOS DE REFERENCIA (CACHEADOS 12h)
# =====================================================================
@st.cache_data(ttl=43200, show_spinner=False)
def get_contacts_map(tenant_id: str) -> dict:
    url = CONFIG["API_BASE_URL"] + '/api.xro/2.0/Contacts?where=' + quote('ContactStatus=="ACTIVE"')
    contacts = paginate_endpoint(url, tenant_id, "Contacts")
    return {
        c["ContactID"]: {
            "group": ", ".join(g["Name"] for g in c.get("ContactGroups", []))
        }
        for c in contacts
    }

@st.cache_data(ttl=43200, show_spinner=False)
def get_tax_rates_map(tenant_id: str) -> dict:
    url = CONFIG["API_BASE_URL"] + '/api.xro/2.0/TaxRates'
    data = fetch_api(url, tenant_id)
    return {r["TaxType"]: r["Name"] for r in data.get("TaxRates", [])}

@st.cache_data(ttl=300, show_spinner=False)
def get_organizations() -> list:
    data = fetch_api(CONFIG["API_BASE_URL"] + "/connections", None)
    return [{"id": o["tenantId"], "name": o["tenantName"]} for o in data]
