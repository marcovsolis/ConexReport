"""Exportación de DataFrames a .xlsx con formato."""

from io import BytesIO

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config import CONFIG

HEADER_FILL  = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT  = Font(color="FFFFFF", bold=True)
ALT_FILL     = PatternFill("solid", fgColor="D6E4F0")
NO_FILL      = PatternFill()  # Constante reutilizable para filas impares
RIGHT_ALIGN  = Alignment(horizontal="right")
HEADER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)

def export_df_to_excel(df: pd.DataFrame, sheet_name: str = "Reporte") -> bytes:
    output = BytesIO()
    numeric_cols = CONFIG["NUMERIC_COLS"]

    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
        ws = writer.sheets[sheet_name]

        # Encabezados: fondo azul + texto blanco + negrita
        for cell in ws[1]:
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = HEADER_ALIGN

        # Filas alternas + formato numérico
        for row_idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
            fill = ALT_FILL if row_idx % 2 == 0 else NO_FILL
            for col_idx, cell in enumerate(row, start=1):
                cell.fill = fill
                col_name = df.columns[col_idx - 1] if col_idx - 1 < len(df.columns) else ""
                if col_name in numeric_cols and isinstance(cell.value, (int, float)):
                    cell.number_format = '#,##0.00'
                    cell.alignment = RIGHT_ALIGN

        # Auto-ancho de columnas
        for col in ws.columns:
            max_len = max(
                (len(str(cell.value)) for cell in col if cell.value is not None),
                default=10,
            )
            ws.column_dimensions[get_column_letter(col[0].column)].width = min(max_len + 3, 55)

        # Fijar fila de encabezado
        ws.freeze_panes = "A2"

    return output.getvalue()


# =====================================================================
