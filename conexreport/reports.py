"""Los 9 reportes: cada función recibe organizaciones y filtros y devuelve un DataFrame."""

import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

import pandas as pd
import streamlit as st

from .config import CONFIG
from .dates import format_date_str, parse_xero_date
from .xero_client import fetch_api, get_contacts_map, get_tax_rates_map, paginate_endpoint


# CÁLCULO DE MONTOS
# =====================================================================
def _safe_float(value, default: float = 0.0) -> float:
    """Convierte un valor a float de forma segura."""
    try:
        return float(value) if value is not None else default
    except (ValueError, TypeError):
        return default

def _calculate_amounts(line: dict, line_amount_type: str) -> dict:
    tax = _safe_float(line.get('TaxAmount'))
    amt = _safe_float(line.get('LineAmount'))
    if line_amount_type == 'Inclusive':
        return {"net": amt - tax, "tax": tax, "gross": amt}
    return {"net": amt, "tax": tax, "gross": amt + tax}


def _build_line_rows(
    base: dict, lines: list, is_detail: bool, t_map: dict,
    line_amount_types: str, doc_total: float, doc_subtotal: float,
    doc_total_tax: float,
) -> list[dict]:
    """Construye filas de detalle o resumen para líneas de un documento.
    Utilizado por reportes de Repeating Invoices e Historial Recurrentes."""
    rows = []
    if is_detail and lines:
        for l in lines:
            amt = _calculate_amounts(l, line_amount_types)
            rows.append({**base,
                "Item":              l.get("ItemCode", ""),
                "Descripción":       l.get("Description", ""),
                "Cuenta":            l.get("AccountCode", ""),
                "Tasa Imp. (Nombre)": t_map.get(l.get("TaxType"), l.get("TaxType", "")),
                "Cant.":             _safe_float(l.get("Quantity")),
                "Precio Unit.":      _safe_float(l.get("UnitAmount")),
                "Neto Línea":        amt["net"],
                "Monto Imp.":        amt["tax"],
                "Bruto Línea":       amt["gross"],
            })
    else:
        rows.append({**base,
            "Item": "", "Descripción": "RESUMEN", "Cuenta": "",
            "Tasa Imp. (Nombre)": "---",
            "Cant.":         1,
            "Precio Unit.":  doc_total,
            "Neto Línea":    doc_subtotal,
            "Monto Imp.":    doc_total_tax,
            "Bruto Línea":   doc_total,
        })
    return rows

# =====================================================================
# HELPERS DE PROGRESO
# =====================================================================
def _make_progress_widgets():
    return st.empty(), st.progress(0), st.empty(), []

def _update_progress(status_ph, progress_bar, completed_ph, completed_list,
                     org_name, idx, total, success=True):
    icon = "OK" if success else "ERR"
    completed_list.append(f"{icon} {org_name}")
    completed_ph.markdown("<br>".join(completed_list), unsafe_allow_html=True)
    progress_bar.progress((idx + 1) / total)

# =====================================================================
# REPORTES
# =====================================================================

# ── 1. Detalle Facturas y NC ──────────────────────────────────────────
def report_detalle_facturas(orgs: list, start_date, end_date) -> pd.DataFrame:
    where = _date_where(start_date, end_date)
    rows  = []
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")
        c_map = get_contacts_map(org["id"])
        t_map = get_tax_rates_map(org["id"])

        invoices = paginate_endpoint(
            CONFIG["API_BASE_URL"] + '/api.xro/2.0/Invoices?where=' + quote(f'Type=="ACCREC" AND {where}'),
            org["id"], "Invoices"
        )
        credit_notes = paginate_endpoint(
            CONFIG["API_BASE_URL"] + '/api.xro/2.0/CreditNotes?where=' + quote(f'Type=="ACCRECCREDIT" AND {where}'),
            org["id"], "CreditNotes"
        )

        for doc, doc_type in [(inv, "Factura") for inv in invoices] + [(cn, "Nota de Crédito") for cn in credit_notes]:
            c_id = doc.get("Contact", {}).get("ContactID")
            sign = -1 if doc_type == "Nota de Crédito" else 1
            for line in doc.get("LineItems", []):
                amt = {k: v * sign for k, v in _calculate_amounts(line, doc.get("LineAmountTypes", "")).items()}
                rows.append({
                    "Organización":    org["name"],
                    "Fuente":          doc_type,
                    "Nº Documento":    doc.get("InvoiceNumber") or doc.get("CreditNoteNumber"),
                    "Referencia":      doc.get("Reference", ""),
                    "Contacto":        doc.get("Contact", {}).get("Name", ""),
                    "Grupo Contacto":  c_map.get(c_id, {}).get("group", ""),
                    "Fecha":           format_date_str(doc.get("DateString")),
                    "Vencimiento":     format_date_str(doc.get("DueDateString")) if doc_type == "Factura" else "",
                    "Estado":          doc.get("Status"),
                    "Moneda":          doc.get("CurrencyCode"),
                    "Descripción Línea": line.get("Description", ""),
                    "Cód. Cuenta":     line.get("AccountCode", ""),
                    "Tasa Impuesto":   t_map.get(line.get("TaxType"), line.get("TaxType", "")),
                    "Cantidad":        _safe_float(line.get("Quantity")),
                    "Precio Unit":     _safe_float(line.get("UnitAmount")),
                    "Neto Línea":      amt["net"],
                    "Monto Imp":       amt["tax"],
                    "Bruto Línea":     amt["gross"],
                })

        _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))

    status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# ── 2. Receivable Invoice Summary ────────────────────────────────────
def report_receivable_summary(orgs: list, start_date, end_date) -> pd.DataFrame:
    where = _date_where(start_date, end_date)
    rows  = []
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")
        c_map = get_contacts_map(org["id"])

        for doc_type, url_suffix, key in [
            ("Factura",         'Invoices?where='    + quote(f'Type=="ACCREC" AND {where}'),          "Invoices"),
            ("Nota de Crédito", 'CreditNotes?where=' + quote(f'Type=="ACCRECCREDIT" AND {where}'),    "CreditNotes"),
        ]:
            docs = paginate_endpoint(CONFIG["API_BASE_URL"] + '/api.xro/2.0/' + url_suffix, org["id"], key)
            for doc in docs:
                c_id   = doc.get("Contact", {}).get("ContactID")
                total  = _safe_float(doc.get("Total"))
                is_inv = doc_type == "Factura"
                due    = _safe_float(doc.get("AmountDue") or doc.get("RemainingCredit"))
                paid   = _safe_float(doc.get("AmountPaid")) if is_inv else total - due
                sign   = 1 if is_inv else -1  # NC restan, para que la columna sume correcto
                rows.append({
                    "Organización":    org["name"],
                    "Tipo":            doc_type,
                    "Nº Documento":    doc.get("InvoiceNumber") or doc.get("CreditNoteNumber"),
                    "Referencia":      doc.get("Reference", ""),
                    "Contacto":        doc.get("Contact", {}).get("Name", ""),
                    "Grupo Contacto":  c_map.get(c_id, {}).get("group", ""),
                    "Fecha":           format_date_str(doc.get("DateString")),
                    "Vencimiento":     format_date_str(doc.get("DueDateString")) if is_inv else "",
                    "Estado":          doc.get("Status"),
                    "Moneda":          doc.get("CurrencyCode"),
                    "SubTotal":        _safe_float(doc.get("SubTotal")) * sign,
                    "Impuesto":        _safe_float(doc.get("TotalTax")) * sign,
                    "Total":           total * sign,
                    "Pagado/Aplicado": paid * sign,
                    "Monto Adeudado":  due * sign,
                })

        _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))

    status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# ── 3. Aged Receivables ───────────────────────────────────────────────
def report_aged_receivables(orgs: list, end_date) -> pd.DataFrame:
    cut_off = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc)
    rows    = []
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")
        c_map      = get_contacts_map(org["id"])
        summary    = {}

        invoices = paginate_endpoint(
            CONFIG["API_BASE_URL"] + '/api.xro/2.0/Invoices?where=' +
            quote('Status=="AUTHORISED" AND Type=="ACCREC" AND AmountDue>0'),
            org["id"], "Invoices"
        )
        for inv in invoices:
            c_id     = inv.get("Contact", {}).get("ContactID")
            currency = inv.get("CurrencyCode", "---")
            key      = f"{c_id}_{currency}"
            if key not in summary:
                summary[key] = {
                    "name": inv.get("Contact", {}).get("Name", ""),
                    "currency": currency, "c_id": c_id,
                    "amounts": [0.0] * 5,
                }
            issued = parse_xero_date(inv.get("DateString"))
            if issued and issued > cut_off:
                continue  # emitida después de la fecha de corte
            due_date = parse_xero_date(inv.get("DueDateString") or inv.get("DateString"))
            if not due_date:
                continue
            days    = (cut_off - due_date).days
            amount  = _safe_float(inv.get("AmountDue"))
            bucket  = 0 if days <= 0 else 1 if days <= 30 else 2 if days <= 60 else 3 if days <= 90 else 4
            summary[key]["amounts"][bucket] += amount

        for item in summary.values():
            total = sum(item["amounts"])
            if abs(total) > 0.01:
                rows.append({
                    "Organización":  org["name"],
                    "Contacto":      item["name"],
                    "Grupo Contacto": c_map.get(item["c_id"], {}).get("group", ""),
                    "Moneda":        item["currency"],
                    "Current":       item["amounts"][0],
                    "< 1 Month":     item["amounts"][1],
                    "1 Month":       item["amounts"][2],
                    "2 Month":       item["amounts"][3],
                    "Older":         item["amounts"][4],
                    "Total":         total,
                })

        _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))

    status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# ── 4. Repeating Invoices ─────────────────────────────────────────────
def _repeating_schedule_str(schedule: dict) -> tuple[str, str, str, str]:
    unit_map = {"MONTHLY": "Mes(es)", "WEEKLY": "Semana(s)", "YEARLY": "Año(s)"}
    unit     = unit_map.get(str(schedule.get("Unit", "")).upper(), schedule.get("Unit", ""))
    freq     = f'Cada {schedule.get("Period", 1)} {unit}'
    end      = format_date_str(schedule.get("EndDate")) if schedule.get("EndDate") else "Indefinido"
    nxt      = format_date_str(schedule.get("NextScheduledDate"))

    d = schedule.get("DueDate")
    due_type = schedule.get("DueDateType")
    if due_type == "DAYSAFTERBILLDATE": due = f"+{d} días"
    elif due_type == "OFFOLLOWINGMONTH": due = f"Día {d} (Mes Sig.)"
    elif due_type == "OFCURRENTMONTH":  due = f"Día {d} (Este Mes)"
    else: due = ""

    return freq, end, nxt, due

def report_repeating_invoices(orgs: list, report_type: str, status_filter: str) -> pd.DataFrame:
    rows      = []
    is_detail = report_type == "DETAIL"
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")
        c_map = get_contacts_map(org["id"])
        t_map = get_tax_rates_map(org["id"])

        url = CONFIG["API_BASE_URL"] + '/api.xro/2.0/RepeatingInvoices'
        if status_filter != "ALL":
            url += '?where=' + quote(f'Status=="{status_filter}"')

        reps = paginate_endpoint(url, org["id"], "RepeatingInvoices", paginated=False)
        seen = set()

        for rep in reps:
            rep_id = rep.get("RepeatingInvoiceID")
            if rep_id in seen:
                continue
            seen.add(rep_id)

            c_id              = rep.get("Contact", {}).get("ContactID")
            schedule          = rep.get("Schedule", {})
            freq, end, nxt, due = _repeating_schedule_str(schedule)

            base = {
                "Organización":       org["name"],
                "Contacto":           rep.get("Contact", {}).get("Name", ""),
                "Grupo Contacto":     c_map.get(c_id, {}).get("group", ""),
                "Próxima Factura":    nxt,
                "Vencimiento":        due,
                "Fecha Final":        end,
                "Frecuencia":         freq,
                "Referencia":         rep.get("Reference", ""),
                "Estado":             rep.get("Status"),
                "Moneda":             rep.get("CurrencyCode"),
                "Impuestos (Inc/Exc)": rep.get("LineAmountTypes"),
            }

            lines = rep.get("LineItems", [])
            rows.extend(_build_line_rows(
                base, lines, is_detail, t_map,
                rep.get("LineAmountTypes", ""),
                _safe_float(rep.get("Total")),
                _safe_float(rep.get("SubTotal")),
                _safe_float(rep.get("TotalTax")),
            ))

        _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))

    status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# ── 5. Historial Facturas Recurrentes Emitidas ───────────────────────
def report_historial_recurrentes_emitidas(orgs: list, start_date, end_date, report_type: str) -> pd.DataFrame:
    where     = _date_where(start_date, end_date)
    is_detail = report_type == "DETAIL"
    rows      = []
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")
        c_map = get_contacts_map(org["id"])
        t_map = get_tax_rates_map(org["id"])

        invoices = paginate_endpoint(
            CONFIG["API_BASE_URL"] + '/api.xro/2.0/Invoices?where=' + quote(f'Type=="ACCREC" AND {where}'),
            org["id"], "Invoices"
        )

        for inv in invoices:
            if not inv.get("RepeatingInvoiceID"):
                continue
            c_id = inv.get("Contact", {}).get("ContactID")
            base = {
                "Organización":             org["name"],
                "Nº Factura":               inv.get("InvoiceNumber", ""),
                "Referencia":               inv.get("Reference", ""),
                "Contacto":                 inv.get("Contact", {}).get("Name", ""),
                "Grupo Contacto":           c_map.get(c_id, {}).get("group", ""),
                "Fecha Emisión":            format_date_str(inv.get("DateString")),
                "Vencimiento":              format_date_str(inv.get("DueDateString")),
                "Estado Factura":           inv.get("Status"),
                "Moneda":                   inv.get("CurrencyCode"),
                "Impuestos (Inc/Exc)":      inv.get("LineAmountTypes"),
                "ID Plantilla Recurrente":  inv.get("RepeatingInvoiceID"),
            }
            lines = inv.get("LineItems", [])
            rows.extend(_build_line_rows(
                base, lines, is_detail, t_map,
                inv.get("LineAmountTypes", ""),
                _safe_float(inv.get("Total")),
                _safe_float(inv.get("SubTotal")),
                _safe_float(inv.get("TotalTax")),
            ))

        _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))

    status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# ── 6. Contactos ──────────────────────────────────────────────────────
def report_contactos(orgs: list, filter_type: str) -> pd.DataFrame:
    rows      = []
    where_map = {"customers": 'IsCustomer==true', "suppliers": 'IsSupplier==true'}
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")
        url = CONFIG["API_BASE_URL"] + '/api.xro/2.0/Contacts'
        if filter_type in where_map:
            url += '?where=' + quote(where_map[filter_type])

        for c in paginate_endpoint(url, org["id"], "Contacts"):
            addr_parts = []
            for a in c.get("Addresses", []):
                parts = filter(None, [a.get("AddressLine1"), a.get("AddressLine2"),
                                      a.get("City"), a.get("Region"),
                                      a.get("Country"), a.get("PostalCode")])
                addr_str = ", ".join(parts)
                if addr_str.strip():
                    addr_parts.append(addr_str)

            rows.append({
                "Organización":    org["name"],
                "Nombre":          c.get("Name", ""),
                "Nº Contacto":     c.get("ContactNumber", ""),
                "Account Number":  c.get("AccountNumber", ""),
                "Tax ID Number":   c.get("TaxNumber", ""),
                "Dirección":       " | ".join(addr_parts),
                "Correo":          c.get("EmailAddress", ""),
                "Grupo Contactos": ", ".join(g["Name"] for g in c.get("ContactGroups", [])),
                "Teléfonos":       "\n".join(
                    f"{p['PhoneType']}: {p['PhoneNumber']}"
                    for p in c.get("Phones", []) if p.get("PhoneNumber")
                ),
                "Es Cliente":   "Sí" if c.get("IsCustomer") else "No",
                "Es Proveedor": "Sí" if c.get("IsSupplier") else "No",
            })

        _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))

    status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# ── 7. Trial Balance ──────────────────────────────────────────────────
def _procesar_filas_trial_balance(rows: list, tipo_actual: str, resultados: list):
    for row in rows:
        if not row:
            continue
        if row.get("RowType") == "Section":
            tipo_actual = row.get("Title", tipo_actual)
        if row.get("RowType") == "Row" and row.get("Cells"):
            cells = row["Cells"]
            raw   = cells[0].get("Value", "").strip()
            m     = re.search(r'\s*\(([^)]+)\)$', raw)
            code  = m.group(1) if m else ""
            name  = raw[:m.start()].strip() if m else raw
            vals  = [
                float(str(c.get("Value", "0")).replace(',', '')) if c.get("Value") else 0.0
                for c in cells[1:]
            ]
            if name and any(v != 0 for v in vals):
                resultados.append([tipo_actual, code, name] + vals)
        if row.get("Rows"):
            _procesar_filas_trial_balance(row["Rows"], tipo_actual, resultados)

def report_trial_balance(orgs: list, date_obj) -> pd.DataFrame:
    date_str  = date_obj.strftime("%Y-%m-%d")
    rows      = []
    failed    = 0
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")
        ok = True
        try:
            data = fetch_api(
                CONFIG["API_BASE_URL"] + '/api.xro/2.0/Reports/TrialBalance?date=' + date_str,
                org["id"]
            )
            if data.get("Reports") and data["Reports"][0].get("Rows"):
                f_rows = []
                _procesar_filas_trial_balance(data["Reports"][0]["Rows"], "", f_rows)
                for r in f_rows:
                    rows.append({
                        "Organización": org["name"], "Tipo": r[0], "Código": r[1], "Cuenta": r[2],
                        "Débito":     r[3] if len(r) > 3 else 0.0,
                        "Crédito":    r[4] if len(r) > 4 else 0.0,
                        "YTD Débito": r[5] if len(r) > 5 else 0.0,
                        "YTD Crédito":r[6] if len(r) > 6 else 0.0,
                    })
        except Exception as e:
            ok = False
            done.append(f"Error en {org['name']}: {e}")
            completed_ph.markdown("<br>".join(done), unsafe_allow_html=True)

        if ok:
            _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))
        else:
            failed += 1
            prog.progress((i + 1) / len(orgs))

    if failed:
        status_ph.warning(f"Completado con errores en {failed} de {len(orgs)} empresas")
    else:
        status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# ── 8. Profit & Loss ──────────────────────────────────────────────────
def _procesar_filas_pl(rows: list, parent_cat: str, resultados: list):
    """Procesa filas del reporte P&L recursivamente. Modifica resultados in-place."""
    for row in rows:
        if row.get("RowType") == "Row" and len(row.get("Cells", [])) > 1:
            raw = row["Cells"][1].get("Value")
            val = float(str(raw).replace(',', '')) if raw else None
            resultados.append({
                "Categoría": parent_cat,
                "Cuenta / Subtotal": row["Cells"][0].get("Value", ""),
                "Monto": val,
            })
        elif row.get("RowType") == "Section":
            title = row.get("Title", "")
            if row.get("Rows"):
                _procesar_filas_pl(row["Rows"], title, resultados)
            summary = row.get("Summary")
            if summary and len(summary.get("Cells", [])) > 1:
                raw = summary["Cells"][1].get("Value")
                val = float(str(raw).replace(',', '')) if raw else None
                resultados.append({
                    "Categoría": parent_cat or title,
                    "Cuenta / Subtotal": summary["Cells"][0].get("Value", ""),
                    "Monto": val,
                })

def report_profit_loss(orgs: list, start_date, end_date) -> pd.DataFrame:
    d1 = start_date.strftime("%Y-%m-%d")
    d2 = end_date.strftime("%Y-%m-%d")
    rows      = []
    failed    = 0
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")
        ok = True
        try:
            data = fetch_api(
                CONFIG["API_BASE_URL"] + f'/api.xro/2.0/Reports/ProfitAndLoss?fromDate={d1}&toDate={d2}',
                org["id"]
            )
            if data.get("Reports") and data["Reports"][0].get("Rows"):
                f_rows = []
                _procesar_filas_pl(data["Reports"][0]["Rows"], "", f_rows)
                for r in f_rows:
                    rows.append({"Organización": org["name"], **r})
        except Exception as e:
            ok = False
            done.append(f"Error en {org['name']}: {e}")
            completed_ph.markdown("<br>".join(done), unsafe_allow_html=True)

        if ok:
            _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))
        else:
            failed += 1
            prog.progress((i + 1) / len(orgs))

    if failed:
        status_ph.warning(f"Completado con errores en {failed} de {len(orgs)} empresas")
    else:
        status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# ── 9. Auditoría General ─────────────────────────────────────────────
def _fetch_history(org_name, type_doc, ref_name, status, doc_id,
                   endpoint_type, org_id, s_date, e_date, has_search) -> list:
    rows = []
    try:
        url    = CONFIG["API_BASE_URL"] + f'/api.xro/2.0/{endpoint_type}/{doc_id}/History'
        h_data = fetch_api(url, org_id)
        time.sleep(CONFIG["HISTORY_SLEEP_DELAY"])
        for rec in h_data.get("HistoryRecords", []):
            rec_date = parse_xero_date(rec.get("DateUTC"))
            if not rec_date:
                continue
            if has_search or s_date <= rec_date <= e_date:
                rows.append({
                    "Organización": org_name, "Tipo Doc": type_doc,
                    "Ref/Nº": ref_name, "Estado": status,
                    "Fecha Evento": format_date_str(rec.get("DateUTC")),
                    "Usuario":  rec.get("User", "Sistema"),
                    "Acción":   rec.get("Changes", "Evento"),
                    "Detalles": rec.get("Details", ""),
                })
    except Exception as e:
        rows.append({
            "Organización": org_name, "Tipo Doc": type_doc,
            "Ref/Nº": ref_name, "Estado": status,
            "Fecha Evento": "Error", "Usuario": "Sistema",
            "Acción": "Error API", "Detalles": str(e),
        })
    return rows

def report_auditoria_general(orgs, start_date, end_date, target, status_filter, search_term) -> pd.DataFrame:
    s_date     = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=timezone.utc)
    # CORREGIDO: sin +timedelta(days=1) — usamos 23:59:59 del día final
    e_date     = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc)
    has_search = bool(search_term and search_term.strip())
    term_lower = search_term.lower().strip() if has_search else ""
    rows       = []
    status_ph, prog, completed_ph, done = _make_progress_widgets()

    for i, org in enumerate(orgs):
        status_ph.info(f"⏳ ({i+1}/{len(orgs)}) {org['name']}")

        if target == "INVOICES":
            parts = ['Type=="ACCREC"']
            if not has_search:
                parts.append(f'Date <= DateTime({e_date.year}, {e_date.month}, {e_date.day})')
            if status_filter == "DELETED_VOIDED": parts.append('Status=="VOIDED"')
            elif status_filter == "ACTIVE":       parts.append('Status!="VOIDED"')

            invoices = paginate_endpoint(
                CONFIG["API_BASE_URL"] + '/api.xro/2.0/Invoices?where=' + quote(" AND ".join(parts)),
                org["id"], "Invoices"
            )
            if has_search:
                invoices = [
                    inv for inv in invoices
                    if term_lower in inv.get("Contact", {}).get("Name", "").lower()
                    or term_lower in inv.get("InvoiceNumber", "").lower()
                ]
            for inv in invoices:
                last_upd = parse_xero_date(inv.get("UpdatedDateUTC")) or datetime(1970, 1, 1, tzinfo=timezone.utc)
                if not has_search and last_upd < s_date:
                    continue
                rows.extend(_fetch_history(
                    org["name"], "Factura", inv.get("InvoiceNumber"), inv.get("Status"),
                    inv.get("InvoiceID"), "Invoices", org["id"], s_date, e_date, has_search,
                ))

        elif target == "REPEATING":
            reps = []
            if status_filter != "DELETED_VOIDED":
                reps.extend(paginate_endpoint(
                    CONFIG["API_BASE_URL"] + '/api.xro/2.0/RepeatingInvoices',
                    org["id"], "RepeatingInvoices", paginated=False,
                ))
            if status_filter != "ACTIVE":
                reps.extend(paginate_endpoint(
                    CONFIG["API_BASE_URL"] + '/api.xro/2.0/RepeatingInvoices?where=' + quote('Status=="DELETED"'),
                    org["id"], "RepeatingInvoices", paginated=False,
                ))
            if has_search:
                reps = [
                    r for r in reps
                    if term_lower in r.get("Contact", {}).get("Name", "").lower()
                    or term_lower in r.get("Reference", "").lower()
                ]
            unique_reps = {r.get("RepeatingInvoiceID"): r for r in reps}.values()
            for rep in unique_reps:
                ref = rep.get("Reference") or (
                    f'Sig: {format_date_str(rep.get("Schedule", {}).get("NextScheduledDate"))}'
                    if rep.get("Schedule", {}).get("NextScheduledDate") else "Sin Ref"
                )
                if has_search:
                    h = _fetch_history(org["name"], "Recurrente", ref, rep.get("Status"),
                                       rep.get("RepeatingInvoiceID"), "RepeatingInvoices",
                                       org["id"], s_date, e_date, has_search)
                    if h:
                        rows.extend(h)
                    else:
                        rows.append({
                            "Organización": org["name"], "Tipo Doc": "Recurrente",
                            "Ref/Nº": ref, "Estado": rep.get("Status"),
                            "Fecha Evento": "Oculta", "Usuario": "Oculto",
                            "Acción": "Estado Actual",
                            "Detalles": "️ API no expone historial.",
                        })
                else:
                    sched = rep.get("Schedule", {})
                    rows.append({
                        "Organización": org["name"], "Tipo Doc": "Recurrente",
                        "Ref/Nº": ref, "Estado": rep.get("Status"),
                        "Fecha Evento": format_date_str(rep.get("UpdatedDateUTC")) or "—",
                        "Usuario": "—", "Acción": "Estado Actual",
                        "Detalles": (
                            f'Contacto: {rep.get("Contact", {}).get("Name", "")} | '
                            f'Frec.: cada {sched.get("Period", 1)} {sched.get("Unit", "")} | '
                            f'Total: {rep.get("CurrencyCode", "")} {rep.get("Total", 0)}'
                        ),
                    })

        elif target == "CONTACTS":
            clauses = []
            # Sanitizar input: escapar comillas para prevenir inyección en query Xero
            safe_term = search_term.strip().replace('"', '\\"') if has_search else ""
            sc = f'Name.Contains("{safe_term}")' if has_search else ""
            if status_filter != "DELETED_VOIDED":
                clauses.append('ContactStatus=="ACTIVE"' + (f' AND {sc}' if sc else ""))
            if status_filter != "ACTIVE":
                clauses.append('ContactStatus=="ARCHIVED"' + (f' AND {sc}' if sc else ""))

            contacts = []
            for w in clauses:
                contacts.extend(paginate_endpoint(
                    CONFIG["API_BASE_URL"] + '/api.xro/2.0/Contacts?where=' + quote(w),
                    org["id"], "Contacts",
                ))
            unique_contacts = {c.get("ContactID"): c for c in contacts}.values()
            for c in unique_contacts:
                last_upd = parse_xero_date(c.get("UpdatedDateUTC")) or datetime(1970, 1, 1, tzinfo=timezone.utc)
                if not has_search and last_upd < s_date:
                    continue
                rows.extend(_fetch_history(
                    org["name"], "Contacto", c.get("Name"), c.get("ContactStatus"),
                    c.get("ContactID"), "Contacts", org["id"], s_date, e_date, has_search,
                ))

        _update_progress(status_ph, prog, completed_ph, done, org["name"], i, len(orgs))

    status_ph.success(f"Completado ({len(orgs)}/{len(orgs)})")
    return pd.DataFrame(rows)


# =====================================================================
# HELPER DE CLÁUSULA WHERE POR FECHA
# =====================================================================
def _date_where(start_date, end_date) -> str:
    if not start_date or not end_date:
        raise ValueError("Las fechas de inicio y fin son obligatorias para este reporte.")
    return (
        f"Date >= DateTime({start_date.year}, {start_date.month}, {start_date.day}) "
        f"AND Date <= DateTime({end_date.year}, {end_date.month}, {end_date.day})"
    )


# =====================================================================
