"""CSV 导出：带 UTF-8 BOM，Excel 打开中文不乱码。"""
from __future__ import annotations

import csv
import io

from fastapi.responses import Response


def csv_response(filename: str, header: list[str], rows: list[list]) -> Response:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    body = (chr(0xFEFF) + buf.getvalue()).encode("utf-8")
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
