<p align="center"><img src="docs/logo.jpg" alt="ConexReport" width="180"></p>

# ConexReport

Genera reportes de Excel listos para compartir a partir de tus datos de **Xero**, de varias empresas a la vez.
Hecho con Python y Streamlit. *(English below.)*

![tests](https://github.com/marcovsolis/ConexReport/actions/workflows/tests.yml/badge.svg)

## Qué hace

Te conectas con tu cuenta de Xero (OAuth 2.0), eliges empresas, eliges un reporte y descargas un `.xlsx` con encabezados, formato numérico y columnas ajustadas.

| Reporte | Qué muestra |
|---|---|
| Detalle de facturas y NC | Cada línea de facturas y notas de crédito de venta (las NC en negativo) |
| Resumen de CxC | Un renglón por documento: total, pagado y adeudado |
| Antigüedad de CxC | Saldo por cliente en tramos: corriente, < 1 mes, 1, 2 y más meses |
| Facturas recurrentes | Plantillas configuradas, en resumen o detalle |
| Historial de recurrentes | Facturas emitidas desde plantillas en un rango de fechas |
| Contactos | Directorio de clientes y proveedores |
| Balance de comprobación | Consolidado de varias empresas a una fecha |
| Estado de resultados (P&L) | Por empresa, en un rango de fechas |
| Auditoría | Historial de cambios (usuario, acción, fecha) de facturas, recurrentes y contactos |

![Pantalla de inicio](docs/screenshot.png)

## Cómo correrlo

**Necesitas:** Python 3.10 o superior (o Docker) y una cuenta de Xero. Si no tienes una, Xero ofrece una empresa demo gratuita para probar.

1. **Crea una app en Xero:** entra a [developer.xero.com](https://developer.xero.com/app/manage), crea una *Web app* y pon como Redirect URI `http://localhost:8501/`.
2. **Configura las credenciales:**
   ```bash
   cp .env.example .env      # Windows: copy .env.example .env
   ```
   Abre `.env` y pega el *Client id* y el *Client secret* de tu app.
3. **Ejecuta**, con Python o con Docker:
   ```bash
   python -m venv .venv
   source .venv/bin/activate      # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   streamlit run app.py
   ```
   ```bash
   docker compose up --build
   ```
4. Abre `http://localhost:8501`, pulsa **Connect to Xero** y autoriza tus empresas.

Si Xero responde *"Invalid redirect_uri"*, revisa que el Redirect URI de tu app y `XERO_REDIRECT_URI` sean idénticos, incluida la `/` final.

La app de Xero en su nivel gratuito admite hasta 5 empresas conectadas, de sobra para uso propio.

## Pruebas

```bash
pip install -r requirements-dev.txt
pytest
```

Incluye una prueba de punta a punta que simula Xero, recorre el flujo de OAuth (incluido un `state` inválido) y genera cada uno de los 9 reportes desde la interfaz.

## Arquitectura

```
app.py                    Interfaz Streamlit (selección de reporte, filtros, descarga)
conexreport/
  config.py               Endpoints, scopes y credenciales desde el entorno
  xero_client.py          OAuth 2.0, refresco de token, reintentos (401/429/5xx) y paginación
  reports.py              Los 9 reportes; cada uno devuelve un DataFrame de pandas
  excel.py                Exportación a .xlsx con formato
  dates.py                Fechas de Xero (/Date(ms)/ e ISO 8601)
  i18n.py                 Textos en español e inglés
tests/                    Tests unitarios y de punta a punta con Xero simulado
```

Detalles que vale la pena mirar:

- **El `state` de OAuth se guarda en disco**, porque al volver de Xero Streamlit abre una sesión nueva y pierde el `session_state`.
- **Respeta los límites de Xero:** lee `Retry-After` en los 429, reintenta los 5xx con espera creciente y refresca el token ante un 401.
- **Scopes granulares y solo lectura**, listos para el retiro de los scopes amplios en septiembre de 2027.

## Seguridad

- Tus credenciales y el token viven solo en tu máquina (`.env` y `data/`, ambos fuera de git).
- El token se guarda en texto plano con permisos `600`. Si lo despliegas para otras personas, cífralo y agrega autenticación propia.
- La app solo lee: no crea ni modifica nada en Xero.

## Limitaciones conocidas

- **Antigüedad de CxC:** usa el saldo pendiente *actual* de cada factura. Con una fecha de corte pasada, los tramos se calculan a esa fecha y se excluyen las facturas posteriores, pero los pagos recibidos después del corte no se reconstruyen.
- **Un solo usuario:** pensado para correr localmente; no tiene cuentas ni control de acceso.
- Los encabezados de las columnas de Excel están en español.

## Historia

Empezó como un SaaS comercial (2025–2026). Lo cerré y publiqué el código como portafolio.

## Licencia

[MIT](LICENSE)

---

## English

**ConexReport** turns your Xero data into formatted Excel reports across multiple organisations: invoice and credit note detail, receivables summary and aging, repeating invoices, contacts, consolidated trial balance, P&L, and an audit log of document changes.

**Quick start:** create a *Web app* at developer.xero.com with redirect URI `http://localhost:8501/`, copy `.env.example` to `.env` with your client ID and secret, then run `streamlit run app.py` (or `docker compose up --build`).

Built with Python, Streamlit, pandas and openpyxl. Read-only granular OAuth scopes, retry and rate-limit handling, tests with mocked API responses. MIT licensed.
