from __future__ import annotations

import os
import tempfile
from pathlib import Path

from openpyxl import Workbook

from .database import Database


LEAD_EXPORT_HEADERS = ("手机号", "产品名", "社交平台名", "来源", "提交时间")
PLATFORM_NAMES = {
    "xiaohongshu": "小红书",
    "wechat": "微信公众号",
}


class LeadExcelExporter:
    def __init__(self, database: Database, output_path: Path):
        self.database = database
        self.output_path = Path(output_path)

    def rebuild(self) -> Path:
        rows = self.database.all(
            "SELECT leads.mobile, products.name AS product_name, leads.platform_id, "
            "leads.source_key, leads.submitted_at "
            "FROM lead_submissions AS leads "
            "JOIN products ON products.id=leads.product_id "
            "ORDER BY leads.submitted_at, leads.id"
        )
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "手机号统计"
        worksheet.append(LEAD_EXPORT_HEADERS)
        for row in rows:
            worksheet.append(
                (
                    row["mobile"],
                    row["product_name"],
                    PLATFORM_NAMES[row["platform_id"]],
                    row["source_key"],
                    row["submitted_at"],
                )
            )
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions
        for column, width in {"A": 16, "B": 24, "C": 18, "D": 30, "E": 34}.items():
            worksheet.column_dimensions[column].width = width

        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{self.output_path.stem}-",
            suffix=".xlsx.tmp",
            dir=self.output_path.parent,
        )
        os.close(descriptor)
        temporary_path = Path(temporary_name)
        try:
            workbook.save(temporary_path)
            with temporary_path.open("rb") as file_handle:
                os.fsync(file_handle.fileno())
            os.replace(temporary_path, self.output_path)
            return self.output_path
        finally:
            workbook.close()
            temporary_path.unlink(missing_ok=True)
