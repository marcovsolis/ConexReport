"""Tests de los reportes con respuestas simuladas de la API de Xero."""
from datetime import date
from io import BytesIO

import openpyxl
import pandas as pd
import pytest

from conexreport import reports
from conexreport.dates import format_date_str, parse_xero_date
from conexreport.excel import export_df_to_excel

ORG = [{"id": "t1", "name": "Demo S.A."}]

INVOICE = {
    "InvoiceID": "i1", "InvoiceNumber": "F-001", "Type": "ACCREC", "Status": "AUTHORISED",
    "Contact": {"ContactID": "c1", "Name": "Cliente A"}, "CurrencyCode": "USD",
    "DateString": "2026-11-01T00:00:00", "DueDateString": "2026-11-15T00:00:00",
    "LineAmountTypes": "Exclusive", "SubTotal": 100, "TotalTax": 13, "Total": 113,
    "AmountPaid": 0, "AmountDue": 113,
    "LineItems": [{"Description": "Servicio", "LineAmount": 100, "TaxAmount": 13, "Quantity": 1, "UnitAmount": 100}],
}
CREDIT = {
    "CreditNoteID": "n1", "CreditNoteNumber": "NC-001", "Type": "ACCRECCREDIT", "Status": "AUTHORISED",
    "Contact": {"ContactID": "c1", "Name": "Cliente A"}, "CurrencyCode": "USD",
    "DateString": "2026-11-05T00:00:00", "LineAmountTypes": "Exclusive",
    "SubTotal": 20, "TotalTax": 2.6, "Total": 22.6, "RemainingCredit": 22.6,
    "LineItems": [{"Description": "Devolución", "LineAmount": 20, "TaxAmount": 2.6, "Quantity": 1, "UnitAmount": 20}],
}


@pytest.fixture(autouse=True)
def fake_api(monkeypatch):
    def paginate(url, tenant_id, key, paginated=True):
        if key == "Invoices":
            # Una factura emitida después del corte del test de antigüedad
            late = {**INVOICE, "InvoiceID": "i2", "DateString": "2026-12-20T00:00:00",
                    "DueDateString": "2026-12-30T00:00:00"}
            return [INVOICE, late] if "AmountDue" in url else [INVOICE]
        if key == "CreditNotes":
            return [CREDIT]
        return []
    monkeypatch.setattr(reports, "paginate_endpoint", paginate)
    monkeypatch.setattr(reports, "get_contacts_map", lambda t: {"c1": {"group": "VIP"}})
    monkeypatch.setattr(reports, "get_tax_rates_map", lambda t: {})


def test_detalle_nota_credito_resta():
    df = reports.report_detalle_facturas(ORG, date(2026, 11, 1), date(2026, 11, 30))
    assert len(df) == 2
    assert df["Neto Línea"].sum() == pytest.approx(80)
    assert df.loc[df["Fuente"] == "Nota de Crédito", "Bruto Línea"].iloc[0] == pytest.approx(-22.6)


def test_resumen_cxc_suma_neta():
    df = reports.report_receivable_summary(ORG, date(2026, 11, 1), date(2026, 11, 30))
    assert df["Total"].sum() == pytest.approx(113 - 22.6)
    assert df["Grupo Contacto"].unique().tolist() == ["VIP"]


def test_antiguedad_ignora_facturas_posteriores_al_corte():
    df = reports.report_aged_receivables(ORG, date(2026, 12, 1))
    assert len(df) == 1
    assert df["Total"].iloc[0] == pytest.approx(113)
    assert df["< 1 Month"].iloc[0] == pytest.approx(113)  # vencida hace 16 días


def test_trial_balance_error_no_rompe(monkeypatch):
    def boom(url, tenant):
        raise RuntimeError("API Error 403")
    monkeypatch.setattr(reports, "fetch_api", boom)
    df = reports.report_trial_balance(ORG, date(2026, 11, 30))
    assert df.empty


def test_fechas_xero():
    assert format_date_str("/Date(1767225600000+0000)/") == "01/01/2026"
    assert parse_xero_date("2026-11-01T00:00:00").day == 1
    assert parse_xero_date(None) is None


def test_excel_formato():
    df = pd.DataFrame({"Contacto": ["A"], "Total": [1234.5]})
    wb = openpyxl.load_workbook(BytesIO(export_df_to_excel(df)))
    ws = wb.active
    assert ws["A1"].font.bold and ws.freeze_panes == "A2"
    assert ws["B2"].number_format == "#,##0.00"
