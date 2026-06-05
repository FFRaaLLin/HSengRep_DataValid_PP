from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd


@dataclass(frozen=True)
class ValidationIssue:
    step: str
    row_number: int
    severity: str
    rule_id: str
    field: str
    value: object
    message: str
    suggestion: str


def load_config(config_path: str | Path) -> dict[str, Any]:
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def read_bank_statement(input_path: str | Path, config: dict[str, Any], sheet_name: str | None = None) -> pd.DataFrame:
    excel = config["excel"]
    sheet = sheet_name or excel["sheet_name"]
    header_row = int(excel.get("header_row", 1))
    df = pd.read_excel(input_path, sheet_name=sheet, header=header_row - 1, dtype=str)
    df = df.dropna(axis=1, how="all")
    df.columns = [_normalize_column_name(column) for column in df.columns]

    ignored = set(excel.get("ignored_columns", []))
    ignored.update(excel.get("ignored_column_names", []))
    df = df[[column for column in df.columns if column not in ignored]]

    required = config["basic_validation"].get("required_columns", [])
    subset = [column for column in required if column in df.columns]
    if subset:
        df = df.dropna(how="all", subset=subset)
    df.attrs["header_row"] = header_row
    return df


class BasicValidator:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.rules = config["basic_validation"]
        self.header_row = int(config["excel"].get("header_row", 1))

    def validate(self, df: pd.DataFrame) -> list[ValidationIssue]:
        issues = self._validate_columns(df)
        if issues:
            return issues

        for index, row in df.iterrows():
            row_number = int(index) + self.header_row + 1
            issues.extend(self._validate_row(row_number, row))
        return issues

    def _validate_columns(self, df: pd.DataFrame) -> list[ValidationIssue]:
        optional = set(self.rules.get("optional_columns", []))
        missing = [
            column
            for column in self.rules.get("required_columns", [])
            if column not in df.columns and column not in optional
        ]
        return [
            _issue("basic", self.header_row, "MISSING_COLUMN", column, "", "缺少必填列", "请检查 sheet 名、表头行或上传模板。")
            for column in missing
        ]

    def _validate_row(self, row_number: int, row: pd.Series) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for column in self.rules.get("required_columns", []):
            if _is_blank(row.get(column)):
                issues.append(_issue("basic", row_number, "REQUIRED_VALUE", column, row.get(column), "必填字段为空", "请补充该字段。"))

        for column in self.rules.get("date_columns", []):
            value = row.get(column)
            if not _is_blank(value) and pd.isna(pd.to_datetime(value, errors="coerce")):
                issues.append(_issue("basic", row_number, "INVALID_DATE", column, value, "日期无法解析", "请使用 Excel 日期或 YYYY-MM-DD 格式。"))

        for column in self.rules.get("amount_columns", []):
            value = row.get(column)
            number = _to_number(value)
            if not _is_blank(value) and number is None:
                issues.append(_issue("basic", row_number, "INVALID_AMOUNT", column, value, "金额不是有效数字", "请检查金额是否包含异常字符。"))
            elif number is not None and number < 0:
                issues.append(_issue("basic", row_number, "NEGATIVE_AMOUNT", column, value, "金额不能为负数", "请用收入/支出列表示方向，不要填负数。"))

        self._validate_amount_pair(row_number, row, issues)
        self._validate_allowed_values(row_number, row, issues)
        return issues

    def _validate_amount_pair(self, row_number: int, row: pd.Series, issues: list[ValidationIssue]) -> None:
        pair = self.rules.get("amount_pair", {})
        income_column = pair.get("income")
        expense_column = pair.get("expense")
        if not income_column or not expense_column:
            return
        income = _to_number(row.get(income_column))
        expense = _to_number(row.get(expense_column))
        has_income = income is not None and income != 0
        has_expense = expense is not None and expense != 0
        field = f"{income_column}/{expense_column}"
        if has_income and has_expense:
            issues.append(_issue("basic", row_number, "INCOME_EXPENSE_CONFLICT", field, "", "收入金额和支出金额不能同时有值", "请只保留一个方向的金额。"))
        elif not has_income and not has_expense:
            issues.append(_issue("basic", row_number, "AMOUNT_REQUIRED", field, "", "收入金额和支出金额不能同时为空或为 0", "请填写收入或支出金额。"))

    def _validate_allowed_values(self, row_number: int, row: pd.Series, issues: list[ValidationIssue]) -> None:
        for column, values in self.rules.get("allowed_values", {}).items():
            value = _to_text(row.get(column))
            if value and value not in set(values):
                issues.append(_issue("basic", row_number, "VALUE_NOT_ALLOWED", column, value, "字段值不在允许范围内", "请在 config/bank_statement_rules.json 中维护允许值，或修正上传数据。"))


class HistoryComparator:
    def __init__(self, db_path: str | Path, config: dict[str, Any]) -> None:
        self.db_path = Path(db_path)
        self.rules = config["history_compare"]
        self.header_row = int(config["excel"].get("header_row", 1))

    def compare(self, df: pd.DataFrame) -> list[ValidationIssue]:
        if not self.rules.get("enabled", False):
            return []
        key_columns = self.rules["key_columns"]
        amount_columns = self.rules.get("amount_columns", [])
        existing = self._load_existing(self.rules.get("table", "historical_bank_transactions"), key_columns, amount_columns)

        issues: list[ValidationIssue] = []
        for index, row in df.iterrows():
            row_number = int(index) + self.header_row + 1
            key = tuple(_to_text(row.get(column)) for column in key_columns)
            if all(not part for part in key):
                continue
            if key not in existing:
                continue
            issues.append(_issue("history", row_number, "DUPLICATE_HISTORY", ",".join(key_columns), "|".join(key), "历史库中已存在相同流水", "请确认是否重复上传，或调整历史比对主键。"))
            for column in amount_columns:
                current = _to_number(row.get(column)) or 0
                old = existing[key].get(column, 0)
                if abs(current - old) > 0.0001:
                    issues.append(_issue("history", row_number, "HISTORY_AMOUNT_CHANGED", column, current, "同一流水的金额与历史库不一致", f"历史库金额为 {old}，请检查是否为修正数据。"))
        return issues

    def _load_existing(self, table: str, key_columns: list[str], amount_columns: list[str]) -> dict[tuple[str, ...], dict[str, float]]:
        columns = key_columns + amount_columns
        sql_columns = ", ".join(f'"{column}"' for column in columns)
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(f'SELECT {sql_columns} FROM "{table}"').fetchall()

        result: dict[tuple[str, ...], dict[str, float]] = {}
        for row in rows:
            key = tuple(_to_text(value) for value in row[: len(key_columns)])
            result[key] = {
                column: (_to_number(value) or 0)
                for column, value in zip(amount_columns, row[len(key_columns) :])
            }
        return result


def issues_to_dataframe(issues: list[ValidationIssue]) -> pd.DataFrame:
    columns = ["step", "row_number", "severity", "rule_id", "field", "value", "message", "suggestion"]
    if not issues:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame([issue.__dict__ for issue in issues], columns=columns)


def _issue(step: str, row_number: int, rule_id: str, field: str, value: object, message: str, suggestion: str) -> ValidationIssue:
    return ValidationIssue(step, row_number, "ERROR", rule_id, field, value, message, suggestion)


def _normalize_column_name(column: object) -> str:
    if column is None:
        return ""
    text = str(column).strip()
    if text.startswith("Unnamed:"):
        return ""
    return text


def _is_blank(value: object) -> bool:
    if value is None:
        return True
    if pd.isna(value):
        return True
    return str(value).strip() == ""


def _to_text(value: object) -> str:
    if _is_blank(value):
        return ""
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d")
    if hasattr(value, "strftime"):
        try:
            return value.strftime("%Y-%m-%d")
        except Exception:
            pass
    text = str(value).strip()
    parsed_date = pd.to_datetime(text, errors="coerce")
    if not pd.isna(parsed_date) and any(separator in text for separator in ("-", "/")):
        return parsed_date.strftime("%Y-%m-%d")
    if text.endswith(".0"):
        return text[:-2]
    return text


def _to_number(value: object) -> float | None:
    if _is_blank(value):
        return None
    number = pd.to_numeric(value, errors="coerce")
    if pd.isna(number):
        return None
    return float(number)
