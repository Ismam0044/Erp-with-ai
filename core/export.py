"""Excel (.xlsx) downloads for lists and reports."""
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def xlsx_response(filename, title, headers, rows, money_columns=(), totals=None):
    """A download of `rows` as a formatted Excel sheet.

    money_columns: 0-based indexes formatted as 2-decimal amounts.
    totals: optional final row (same length as headers), shown in bold.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]  # Excel's sheet-name limit

    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"A2i ERP · exported {timezone.localtime():%d %b %Y %I:%M %p}"])
    ws["A2"].font = Font(italic=True, color="808080")
    ws.append([])

    header_row = ws.max_row + 1
    ws.append(headers)
    for cell in ws[header_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="4F46E5")
        cell.alignment = Alignment(vertical="center")

    def clean(value):
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, datetime):
            return timezone.localtime(value).replace(tzinfo=None) if timezone.is_aware(value) else value
        return value

    for row in rows:
        ws.append([clean(v) for v in row])
    if totals:
        ws.append([clean(v) for v in totals])
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)

    first_data = header_row + 1
    for col in money_columns:
        for (cell,) in ws.iter_rows(min_row=first_data, min_col=col + 1, max_col=col + 1):
            cell.number_format = "#,##0.00"
    for row in ws.iter_rows(min_row=first_data):
        for cell in row:
            if isinstance(cell.value, datetime):
                cell.number_format = "dd-mmm-yyyy hh:mm"
            elif isinstance(cell.value, date):
                cell.number_format = "dd-mmm-yyyy"

    # Column widths from the longest value (capped), header row frozen.
    for idx, header in enumerate(headers, start=1):
        longest = max(
            [len(str(header))]
            + [len(str(c.value)) for (c,) in ws.iter_rows(min_row=first_data, min_col=idx, max_col=idx) if c.value is not None]
        )
        ws.column_dimensions[get_column_letter(idx)].width = min(max(longest + 2, 10), 45)
    ws.freeze_panes = ws.cell(row=first_data, column=1)

    buffer = BytesIO()
    wb.save(buffer)
    response = HttpResponse(buffer.getvalue(), content_type=XLSX_TYPE)
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    return response
