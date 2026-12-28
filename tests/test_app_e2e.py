"""Prueba de punta a punta de la interfaz con un Xero simulado.

Recorre lo que haría una persona: conectar Xero (OAuth), elegir cada uno de los
9 reportes, generarlo y comprobar que aparece el botón de descarga del Excel.
"""
import json
import os
from unittest import mock
from urllib.parse import parse_qs, urlparse

import pytest
from streamlit.testing.v1 import AppTest

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")

INVOICE = {
    "InvoiceID": "i1", "InvoiceNumber": "F-001", "Type": "ACCREC", "Status": "AUTHORISED",
    "RepeatingInvoiceID": "r1", "UpdatedDateUTC": "/Date(1797000000000+0000)/",
    "Contact": {"ContactID": "c1", "Name": "Cliente A"}, "CurrencyCode": "USD",
    "DateString": "2026-12-01T00:00:00", "DueDateString": "2026-12-15T00:00:00",
    "LineAmountTypes": "Exclusive", "SubTotal": 100, "TotalTax": 13, "Total": 113,
    "AmountPaid": 0, "AmountDue": 113,
    "LineItems": [{"Description": "Servicio", "LineAmount": 100, "TaxAmount": 13,
                   "Quantity": 1, "UnitAmount": 100, "AccountCode": "400"}],
}
REPEATING = {**INVOICE, "RepeatingInvoiceID": "r1", "Reference": "Mensual",
             "Schedule": {"Period": 1, "Unit": "MONTHLY", "NextScheduledDate": "2027-01-01T00:00:00"}}
CONTACT = {"ContactID": "c1", "Name": "Cliente A", "IsCustomer": True, "ContactStatus": "ACTIVE",
           "UpdatedDateUTC": "/Date(1797000000000+0000)/", "ContactGroups": [{"Name": "VIP"}]}
REPORT_TB = {"Reports": [{"Rows": [{"RowType": "Section", "Title": "Activos", "Rows": [
    {"RowType": "Row", "Cells": [{"Value": "Caja (100)"}, {"Value": "500"}, {"Value": ""},
                                 {"Value": "500"}, {"Value": ""}]}]}]}]}
REPORT_PL = {"Reports": [{"Rows": [{"RowType": "Section", "Title": "Ingresos", "Rows": [
    {"RowType": "Row", "Cells": [{"Value": "Ventas"}, {"Value": "1000"}]}],
    "Summary": {"Cells": [{"Value": "Total Ingresos"}, {"Value": "1000"}]}}]}]}
HISTORY = {"HistoryRecords": [{"DateUTC": "/Date(1797000000000+0000)/", "User": "Ana",
                               "Changes": "Edited", "Details": "Cambio de monto"}]}


class FakeResponse:
    def __init__(self, payload, status=200):
        self.status_code = status
        self._payload = payload
        self.content = json.dumps(payload).encode()
        self.text = self.content.decode()
        self.headers = {}

    def json(self):
        return self._payload


def fake_get(url, headers=None, timeout=None, **kw):
    path = urlparse(url).path
    if path == "/connections":
        return FakeResponse([{"tenantId": "t1", "tenantName": "Demo S.A."}])
    if path.endswith("/History"):
        return FakeResponse(HISTORY)
    page = parse_qs(urlparse(url).query).get("page", ["1"])[0]
    if page != "1":  # una sola página de datos
        key = path.rsplit("/", 1)[-1]
        return FakeResponse({key: []})
    table = {
        "/api.xro/2.0/Invoices": {"Invoices": [INVOICE]},
        "/api.xro/2.0/CreditNotes": {"CreditNotes": []},
        "/api.xro/2.0/Contacts": {"Contacts": [CONTACT]},
        "/api.xro/2.0/TaxRates": {"TaxRates": [{"TaxType": "OUTPUT", "Name": "IVA 13%"}]},
        "/api.xro/2.0/RepeatingInvoices": {"RepeatingInvoices": [REPEATING]},
        "/api.xro/2.0/Reports/TrialBalance": REPORT_TB,
        "/api.xro/2.0/Reports/ProfitAndLoss": REPORT_PL,
    }
    return FakeResponse(table.get(path, {}), 200 if path in table else 404)


def fake_post(url, headers=None, data=None, timeout=None, **kw):
    assert data["grant_type"] in ("authorization_code", "refresh_token")
    return FakeResponse({"access_token": "AT", "refresh_token": "RT", "expires_in": 1800})


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XERO_CLIENT_ID", "id")
    monkeypatch.setenv("XERO_CLIENT_SECRET", "secret")
    import conexreport.config as cfg
    monkeypatch.setitem(cfg.CONFIG, "TOKEN_FILE", str(tmp_path / "token.json"))
    monkeypatch.setitem(cfg.CONFIG, "STATE_FILE", str(tmp_path / "state.txt"))
    with mock.patch("requests.get", side_effect=fake_get), \
         mock.patch("requests.post", side_effect=fake_post):
        yield cfg.CONFIG


def _connect(cfg):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    state = open(cfg["STATE_FILE"]).read()
    # Simula el regreso desde Xero con el code y el state correctos
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["code"] = "abc"
    at.query_params["state"] = state
    at.run()
    assert not at.exception
    assert os.path.exists(cfg["TOKEN_FILE"])
    return at


def test_state_invalido_se_rechaza(env):
    AppTest.from_file(APP, default_timeout=60).run()
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["code"] = "abc"
    at.query_params["state"] = "otro"
    at.run()
    assert not os.path.exists(env["TOKEN_FILE"])
    assert any("state" in e.value for e in at.error)


@pytest.mark.parametrize("report", [
    "rpt_detalle", "rpt_receivable", "rpt_aged", "rpt_repeating", "rpt_historial",
    "rpt_contacts", "rpt_trial_balance", "rpt_audit", "rpt_pnl",
])
def test_cada_reporte_genera_excel(env, report):
    at = _connect(env)
    at.run()
    sel = [s for s in at.selectbox if s.label in ("Seleccione el Reporte", "Select Report")][0]
    sel.set_value(report).run()
    gen = [b for b in at.button if b.label in ("Generar Reporte", "Generate Report")][0]
    gen.click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    assert at.get("download_button"), f"{report}: no apareció el botón de descarga"
