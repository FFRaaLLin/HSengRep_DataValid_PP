from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
DB_PATH = DATA_DIR / "precheck_rules.db"
EXCEL_PATH = DATA_DIR / "sample_bank_statement.xlsx"


HEADERS = ["公司名称", "币种", "日期", "银行名称", "银行账号", "收支类型", "收支大类", "收支小类", "对方银行", "对方账号", "备注", "支出金额", "收入金额", "调拨匹配"]


def reset_database() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE historical_bank_transactions (
                "公司名称" TEXT,
                "币种" TEXT,
                "日期" TEXT,
                "银行名称" TEXT,
                "银行账号" TEXT,
                "收支大类" TEXT,
                "收支小类" TEXT,
                "备注" TEXT,
                "支出金额" REAL,
                "收入金额" REAL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO historical_bank_transactions
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("PALMPAY LIMITED", "尼日利亚奈拉", "2026-04-01", "ACCESS", "1481330552", "清算款", "ACCESS_POS_ACCESS", "", 0, 781411886.08),
        )


def write_sample_upload() -> None:
    rows = [
        ["PALMPAY LIMITED", "尼日利亚奈拉", "2026-04-01", "ACCESS", "1481330552", "ACCESS_POS_ACCESS_清算款", "清算款", "ACCESS_POS_ACCESS", "", "", "", 0, 781411886.08, ""],
        ["PALMPAY LIMITED", "尼日利亚奈拉", "", "ACCESS", "1481330552", "ACCESS_POS_ACCESS_清算款", "清算款", "ACCESS_POS_ACCESS", "", "", "日期为空", 0, 100, ""],
        ["PALMPAY LIMITED", "尼日利亚奈拉", "2026-04-03", "ACCESS", "1481330552", "ACCESS_POS_ACCESS_清算款", "清算款", "ACCESS_POS_ACCESS", "", "", "收支都填", 10, 100, ""],
        ["PALMPAY LIMITED", "尼日利亚奈拉", "2026-04-04", "ACCESS", "1481330552", "ACCESS_POS_ACCESS_清算款", "未知类别", "ACCESS_POS_ACCESS", "", "", "类别不在配置", 0, 200, ""],
    ]
    df = pd.DataFrame(rows, columns=HEADERS)
    with pd.ExcelWriter(EXCEL_PATH, engine="openpyxl") as writer:
        pd.DataFrame([["demo"], ["demo"]]).to_excel(writer, sheet_name="银行解析", index=False, header=False)
        df.to_excel(writer, sheet_name="银行解析", index=False, startrow=2)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    reset_database()
    write_sample_upload()
    print(f"Created {EXCEL_PATH}")
    print(f"Created {DB_PATH}")


if __name__ == "__main__":
    main()
