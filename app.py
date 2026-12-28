"""ConexReport — reportes de Xero a Excel (Streamlit).

Ejecutar:  streamlit run app.py"""

import logging
import os
import time
from datetime import datetime

import streamlit as st

from conexreport.config import CONFIG, get_xero_credentials
from conexreport.excel import export_df_to_excel
from conexreport.i18n import t
from conexreport.reports import (
    report_aged_receivables, report_auditoria_general, report_contactos,
    report_detalle_facturas, report_historial_recurrentes_emitidas,
    report_profit_loss, report_receivable_summary, report_repeating_invoices,
    report_trial_balance,
)
from conexreport.xero_client import (
    exchange_code, get_auth_url, get_organizations, load_token, refresh_token_if_needed,
)

# =====================================================================
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# =====================================================================
# CONFIGURACIÓN GLOBAL
# =====================================================================
st.set_page_config(page_title="ConexReport", page_icon="", layout="wide", initial_sidebar_state="expanded")

st.markdown("""
<style>
/* ── Hide Streamlit defaults ──────────────────────────── */
#MainMenu, footer, .stDeployButton,
[data-testid="stDecoration"],
[data-testid="stToolbarActions"],
[data-testid="manage-app-button"],
button[title="Deploy"],
div.stDeployButton,
#stDecoration {
    display: none !important;
    visibility: hidden !important;
    height: 0 !important; width: 0 !important;
    overflow: hidden !important;
    position: absolute !important; left: -9999px !important;
}
/* Slate/Blue palette matching website */
.stApp { background: #020617 !important; }
header[data-testid="stHeader"] { background: rgba(2,6,23,0.95) !important; }
[data-testid="stSidebar"] { background: #0f172a !important; border-right: 1px solid rgba(255,255,255,.06) !important; }
/* Blue accent everywhere — NO red */
.stButton>button[kind="primary"] { background: #3b82f6 !important; border: none !important; border-radius: 8px !important; }
.stButton>button[kind="primary"]:hover { background: #2563eb !important; }
.stButton>button { border-radius: 8px !important; border-color: rgba(255,255,255,.1) !important; }
a { color: #3b82f6 !important; }
/* Tabs blue */
.stTabs [data-baseweb="tab-highlight"] { background-color: #3b82f6 !important; }
.stTabs [aria-selected="true"] { color: #3b82f6 !important; }
/* Inputs */
.stTextInput>div>div>input { background: #0f172a !important; border-color: rgba(255,255,255,.08) !important; border-radius: 8px !important; }
.stTextInput>div>div>input:focus { border-color: #3b82f6 !important; }
.stSelectbox>div>div { background: #0f172a !important; border-color: rgba(255,255,255,.08) !important; }
.stMultiSelect>div>div { background: #0f172a !important; border-color: rgba(255,255,255,.08) !important; }
/* Success/warning/error with blue tones */
.stSuccess { background: rgba(34,197,94,.08) !important; border-color: rgba(34,197,94,.2) !important; }
/* Popover */
[data-testid="stPopover"] { border-color: rgba(255,255,255,.08) !important; }


/* ── Ocultar modal nativo de conexión ─────────────────────────────── */
div[data-baseweb="modal"] { display: none !important; }

/* ── Status badge de reconexión (esquina) ─────────────────────────── */
div[data-testid="stConnectionStatus"] {
    background: linear-gradient(135deg, #1a1d2e, #0f1219) !important;
    border: 1px solid rgba(99, 130, 255, 0.3) !important;
    border-radius: 10px !important;
    padding: 8px 14px !important;
    box-shadow: 0 4px 20px rgba(0, 0, 0, 0.3) !important;
}
div[data-testid="stConnectionStatus"] label,
div[data-testid="stConnectionStatus"] span {
    color: #8892a8 !important;
    font-size: 0.78rem !important;
}
</style>
""", unsafe_allow_html=True)



def render_custom_menu():
    # ── Idioma ────────────────────────────────────────────────────────
    lang_options = ["Español", "English"]
    current_lang = st.session_state.get("language", "en")
    lang_index = 0 if current_lang == "es" else 1

    lang_choice = st.radio(
        t("language_label"), lang_options,
        index=lang_index, key="lang_selector",
    )
    new_lang = "es" if lang_choice == "Español" else "en"
    if new_lang != current_lang:
        st.session_state["language"] = new_lang
        st.rerun()

    st.markdown("---")

    # ── Tema ──────────────────────────────────────────────────────────
    config_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".streamlit")
    config_path = os.path.join(config_dir, "config.toml")
    current_base = "dark"
    if os.path.exists(config_path):
        try:
            content = open(config_path, encoding="utf-8").read()
            if 'base="light"' in content or "base='light'" in content or 'base = "light"' in content:
                current_base = "light"
        except OSError:
            pass

    # Usar selectbox en vez de radio para evitar bug visual
    theme_options = ["Dark", "Light"]
    theme_idx = 0 if current_base == "dark" else 1
    theme_choice = st.selectbox(
        t("theme_label"),
        theme_options,
        index=theme_idx,
        key="theme_selector_v2",
    )
    selected_base = "dark" if "Dark" in theme_choice else "light"

    if selected_base != current_base:
        try:
            os.makedirs(config_dir, exist_ok=True)
            with open(config_path, "w", encoding="utf-8") as f:
                f.write(f'[theme]\nbase="{selected_base}"\n\n[server]\nheadless = true\nmaxUploadSize = 50\n\n[client]\ntoolbarMode = "minimal"\n\n[browser]\ngatherUsageStats = false\n')
            time.sleep(0.3)
            st.rerun()
        except OSError:
            st.warning(t("theme_readonly_warn"))

# =====================================================================

REPORT_KEYS = [
    "rpt_detalle", "rpt_receivable", "rpt_aged", "rpt_repeating",
    "rpt_historial", "rpt_contacts", "rpt_trial_balance", "rpt_audit", "rpt_pnl",
]

def _handle_oauth_callback() -> None:
    """Procesa el regreso desde Xero (``?code=...&state=...``) y guarda el token.

    El ``state`` se guarda en disco antes de redirigir, porque Streamlit abre una
    sesión nueva al volver de Xero y el ``session_state`` original se pierde.
    """
    params = st.query_params
    code, state = params.get("code"), params.get("state")
    if not code:
        return
    expected = ""
    if os.path.exists(CONFIG["STATE_FILE"]):
        with open(CONFIG["STATE_FILE"], encoding="utf-8") as f:
            expected = f.read().strip()
        os.remove(CONFIG["STATE_FILE"])
    st.query_params.clear()
    if not expected or state != expected:
        logger.warning("OAuth state inválido o ausente; se ignora el callback.")
        st.error("OAuth state mismatch. Try connecting again.")
        return
    creds = get_xero_credentials()
    if exchange_code(creds["client_id"], creds["client_secret"], code):
        logger.info("Token de Xero obtenido.")
        st.rerun()


def main() -> None:
    """Punto de entrada de la interfaz."""
    if "language" not in st.session_state:
        st.session_state["language"] = "es"
    lang = st.session_state["language"]

    _handle_oauth_callback()

    col_title, col_menu = st.columns([8.5, 1.5])
    with col_title:
        st.markdown("<h1 style='margin-bottom:20px;margin-top:-15px;'>ConexReport</h1>",
                    unsafe_allow_html=True)
    with col_menu:
        with st.popover(t("menu_button")):
            render_custom_menu()

    creds = get_xero_credentials()
    if not creds["client_id"] or not creds["client_secret"]:
        st.warning(t("sidebar_setup"))
        return
    client_id, client_secret = creds["client_id"], creds["client_secret"]

    # ── Sidebar: conexión con Xero ───────────────────────────────────
    with st.sidebar:
        st.header("Xero")
        if not load_token():
            st.link_button("Connect to Xero", get_auth_url(client_id), width="stretch")
            st.caption("Serás redirigido a Xero para autorizar." if lang == "es"
                       else "You'll be redirected to Xero to authorize.")
        else:
            st.success(t("connected"))
            if st.button(t("btn_disconnect")):
                if os.path.exists(CONFIG["TOKEN_FILE"]):
                    os.remove(CONFIG["TOKEN_FILE"])
                st.session_state["token"] = None
                st.rerun()

    if not (load_token() and refresh_token_if_needed(client_id, client_secret)):
        st.info("Conecta tu cuenta de Xero en la barra lateral para comenzar." if lang == "es"
                else "Connect your Xero account in the sidebar to get started.")
        return

    try:
        orgs = get_organizations()
    except Exception as e:  # noqa: BLE001 — se muestra al usuario
        st.error(t("orgs_error").format(e))
        return

    org_options = {o["name"]: o for o in orgs}
    org_names_list = list(org_options.keys())
    report_display = {key: t(key) for key in REPORT_KEYS}

    st.header(t("report_header"))

    # ── Selector de reportes organizado por categorías ────────────────
    REPORT_CATEGORIES = {
        ("Facturación" if lang == "es" else "Invoicing"): [
            "rpt_detalle", "rpt_receivable", "rpt_aged",
        ],
        ("Recurrentes" if lang == "es" else "Recurring"): [
            "rpt_repeating", "rpt_historial",
        ],
        ("Contabilidad" if lang == "es" else "Accounting"): [
            "rpt_trial_balance", "rpt_pnl",
        ],
        ("Otros" if lang == "es" else "Other"): [
            "rpt_contacts", "rpt_audit",
        ],
    }

    REPORT_DESCRIPTIONS = {
        "rpt_detalle":       "Líneas de facturas y notas de crédito" if lang == "es" else "Invoice and CN line items",
        "rpt_receivable":    "Resumen de cuentas por cobrar" if lang == "es" else "Receivable summary",
        "rpt_aged":          "Antigüedad de saldos" if lang == "es" else "Aging analysis",
        "rpt_repeating":     "Facturas recurrentes configuradas" if lang == "es" else "Configured recurring invoices",
        "rpt_historial":     "Facturas emitidas por plantillas" if lang == "es" else "Invoices from templates",
        "rpt_trial_balance": "Balance consolidado multi-empresa" if lang == "es" else "Multi-org trial balance",
        "rpt_pnl":           "Estado de resultados" if lang == "es" else "Income statement",
        "rpt_contacts":      "Directorio de clientes/proveedores" if lang == "es" else "Client/supplier directory",
        "rpt_audit":         "Historial de cambios en documentos" if lang == "es" else "Document change history",
    }

    # Construir opciones con categoría y descripción
    flat_options = []
    for cat, keys in REPORT_CATEGORIES.items():
        for k in keys:
            if k in report_display:
                flat_options.append(k)

    selected_display = st.selectbox(
        t("select_report"),
        flat_options,
        format_func=lambda k: f"{t(k)}  —  {REPORT_DESCRIPTIONS.get(k, '')}",
    )
    report_key = selected_display

    # Selección de empresas con límite
    selected_names = st.multiselect(
        t("select_companies"),
        options=org_names_list,
        default=org_names_list[:1],
    )
    selected_orgs = [org_options[n] for n in selected_names]

    st.markdown(t("report_config"))
    col1, col2 = st.columns(2)
    today     = datetime.now()
    first_day = today.replace(day=1)

    # Valores por defecto
    start_date = end_date = as_of_date = None
    contact_filter   = "all"
    repeating_type   = "SUMMARY"
    repeating_status = "AUTHORISED"
    audit_target = "INVOICES"
    audit_status = "ALL"
    audit_search = ""

    if report_key in ("rpt_detalle", "rpt_receivable", "rpt_pnl"):
        with col1: start_date = st.date_input(t("start_date"), value=first_day)
        with col2: end_date   = st.date_input(t("end_date"),   value=today)

    elif report_key == "rpt_aged":
        with col1: end_date = st.date_input(t("cutoff_date"), value=today)
        st.caption("Usa los saldos pendientes actuales de Xero; solo los tramos se calculan a la fecha de corte."
                   if lang == "es" else
                   "Uses current outstanding balances from Xero; only the buckets are aged to the cutoff date.")

    elif report_key == "rpt_trial_balance":
        with col1: as_of_date = st.date_input(t("report_date"), value=today)

    elif report_key == "rpt_contacts":
        contact_filter = st.selectbox(
            t("show_filter"),
            [("all", t("filter_all")), ("customers", t("filter_customers")), ("suppliers", t("filter_suppliers"))],
            format_func=lambda x: x[1],
        )[0]

    elif report_key == "rpt_repeating":
        with col1:
            repeating_type = st.selectbox(
                t("type_label"),
                [("SUMMARY", t("type_summary")), ("DETAIL", t("type_detail"))],
                format_func=lambda x: x[1],
            )[0]
        with col2:
            repeating_status = st.selectbox(
                t("status_label"),
                [("ALL", t("status_all")), ("AUTHORISED", t("status_authorised")), ("DRAFT", t("status_draft"))],
                index=1, format_func=lambda x: x[1],
            )[0]

    elif report_key == "rpt_historial":
        with col1: start_date = st.date_input(t("emission_start"), value=first_day)
        with col2: end_date   = st.date_input(t("emission_end"),   value=today)
        repeating_type = st.selectbox(
            t("type_label"),
            [("SUMMARY", t("type_summary")), ("DETAIL", t("type_detail"))],
            format_func=lambda x: x[1],
        )[0]

    elif report_key == "rpt_audit":
        with col1: start_date = st.date_input(t("event_start"), value=first_day)
        with col2: end_date   = st.date_input(t("event_end"),   value=today)
        col3, col4 = st.columns(2)
        with col3:
            audit_target = st.selectbox(
                t("audit_what"),
                [("INVOICES", t("audit_invoices")), ("REPEATING", t("audit_repeating")), ("CONTACTS", t("audit_contacts"))],
                format_func=lambda x: x[1],
            )[0]
        with col4:
            audit_status = st.selectbox(
                t("doc_status"),
                [("ALL", t("status_all")), ("ACTIVE", t("status_active")), ("DELETED_VOIDED", t("status_deleted"))],
                format_func=lambda x: x[1],
            )[0]
        audit_search = st.text_input(
            t("search_label"),
            placeholder=t("search_placeholder"),
        )

    st.write("---")

    if st.button(t("btn_generate"), type="primary"):
        if not selected_orgs:
            st.warning(t("warn_select_company"))
            return

        dispatch = {
            "rpt_detalle":       lambda: report_detalle_facturas(selected_orgs, start_date, end_date),
            "rpt_receivable":    lambda: report_receivable_summary(selected_orgs, start_date, end_date),
            "rpt_aged":          lambda: report_aged_receivables(selected_orgs, end_date),
            "rpt_repeating":     lambda: report_repeating_invoices(selected_orgs, repeating_type, repeating_status),
            "rpt_historial":     lambda: report_historial_recurrentes_emitidas(selected_orgs, start_date, end_date, repeating_type),
            "rpt_contacts":      lambda: report_contactos(selected_orgs, contact_filter),
            "rpt_trial_balance": lambda: report_trial_balance(selected_orgs, as_of_date),
            "rpt_pnl":           lambda: report_profit_loss(selected_orgs, start_date, end_date),
            "rpt_audit":         lambda: report_auditoria_general(selected_orgs, start_date, end_date, audit_target, audit_status, audit_search),
        }
        try:
            df = dispatch[report_key]()
        except Exception as e:  # noqa: BLE001
            st.error(t("error_generation").format(e))
            return

        if df is not None and not df.empty:
            st.success(t("success_report").format(len(df)))
            st.dataframe(df.head(200), width="stretch")
            st.download_button(
                label=t("btn_download"),
                data=export_df_to_excel(df, "Reporte_Xero"),
                file_name=f"Report_{report_key}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        else:
            st.info(t("no_data"))


main()

