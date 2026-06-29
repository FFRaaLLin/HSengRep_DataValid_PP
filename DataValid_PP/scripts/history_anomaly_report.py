from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Iterable

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from precheck_engine import load_config, read_bank_statement  # noqa: E402


FIELD_MAP = {
    "公司名称": "company_name",
    "币种": "currency",
    "日期": "transaction_date",
    "银行名称": "bank_name",
    "银行账号": "bank_account",
    "收支类型": "direction",
    "收支大类": "major_category",
    "收支小类": "minor_category",
    "备注": "remark",
    "支出金额": "expense_amount",
    "收入金额": "income_amount",
}
DIMENSIONS = ["company_name", "currency", "bank_name", "bank_account", "major_category", "minor_category"]
AMOUNT_COLUMNS = ["income_amount", "expense_amount", "net_amount"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a historical anomaly report from bank statement Excel files.")
    parser.add_argument("--inputs", nargs="+", help="Excel files to import into history.")
    parser.add_argument("--input-glob", default=None, help="Glob pattern for Excel files, for example C:/data/*.xlsx.")
    parser.add_argument("--config", default="config/bank_statement_rules.json", help="Validation config JSON.")
    parser.add_argument("--db", default="data/history_transactions.db", help="SQLite history database.")
    parser.add_argument("--output", default="output/history_anomaly_report.xlsx", help="Excel report output.")
    parser.add_argument("--target-month", default=None, help="Month to inspect, YYYY-MM. Defaults to latest month in data.")
    parser.add_argument(
        "--compare-mode",
        choices=["same-period", "full-month"],
        default="same-period",
        help="same-period compares prior months only up to the target month's max day.",
    )
    parser.add_argument("--reset-db", action="store_true", help="Clear and rebuild the SQLite history table before import.")
    parser.add_argument("--increase-pct", type=float, default=1.0, help="MoM increase threshold. 1.0 means +100%.")
    parser.add_argument("--decrease-pct", type=float, default=-0.7, help="MoM decrease threshold. -0.7 means -70%.")
    parser.add_argument("--avg-multiple", type=float, default=3.0, help="Current amount >= N * 3-month average is abnormal.")
    parser.add_argument("--low-avg-ratio", type=float, default=0.3, help="Current amount <= N * 3-month average is abnormal.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_paths = _resolve_inputs(args.inputs or [], args.input_glob)
    if not input_paths:
        raise SystemExit("No input Excel files provided.")

    config = load_config(args.config)
    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(db_path) as conn:
        ensure_schema(conn)
        if args.reset_db:
            conn.execute("DELETE FROM history_transactions")
        imported_rows = import_excels(conn, input_paths, config)
        tx = pd.read_sql_query("SELECT * FROM history_transactions", conn, parse_dates=["transaction_date"])

    if tx.empty:
        raise SystemExit("No usable transaction rows were imported.")

    report = build_report(
        tx,
        target_month=args.target_month,
        compare_mode=args.compare_mode,
        increase_pct=args.increase_pct,
        decrease_pct=args.decrease_pct,
        avg_multiple=args.avg_multiple,
        low_avg_ratio=args.low_avg_ratio,
    )
    write_report(report, Path(args.output))

    print(f"Imported rows: {imported_rows}")
    print(f"History DB: {db_path}")
    print(f"Target month: {report['target_month']}")
    print(f"Report: {args.output}")
    print(f"Abnormal increase/decrease rows: {len(report['anomalies'])}")
    print(f"New combinations: {len(report['new_combinations'])}")
    print(f"Missing combinations: {len(report['missing_combinations'])}")
    return 0


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS history_transactions (
            transaction_id TEXT PRIMARY KEY,
            transaction_date TEXT,
            month TEXT,
            company_name TEXT,
            currency TEXT,
            bank_name TEXT,
            bank_account TEXT,
            direction TEXT,
            major_category TEXT,
            minor_category TEXT,
            remark TEXT,
            income_amount REAL,
            expense_amount REAL,
            net_amount REAL,
            source_file TEXT,
            source_row_number INTEGER,
            import_time TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def import_excels(conn: sqlite3.Connection, paths: list[Path], config: dict) -> int:
    total = 0
    for path in paths:
        df = read_bank_statement(path, config)
        normalized = normalize_transactions(df, path, int(config["excel"].get("header_row", 1)))
        if normalized.empty:
            continue
        normalized.to_sql("_history_import", conn, if_exists="replace", index=False)
        conn.execute(
            """
            INSERT OR REPLACE INTO history_transactions (
                transaction_id, transaction_date, month, company_name, currency, bank_name,
                bank_account, direction, major_category, minor_category, remark,
                income_amount, expense_amount, net_amount, source_file, source_row_number
            )
            SELECT
                transaction_id, transaction_date, month, company_name, currency, bank_name,
                bank_account, direction, major_category, minor_category, remark,
                income_amount, expense_amount, net_amount, source_file, source_row_number
            FROM _history_import
            """
        )
        conn.execute("DROP TABLE _history_import")
        total += len(normalized)
    conn.commit()
    return total


def normalize_transactions(df: pd.DataFrame, source_file: Path, header_row: int) -> pd.DataFrame:
    data = pd.DataFrame()
    for source, target in FIELD_MAP.items():
        data[target] = df[source] if source in df.columns else ""

    data["transaction_date"] = pd.to_datetime(data["transaction_date"], errors="coerce")
    data = data[data["transaction_date"].notna()].copy()
    data["month"] = data["transaction_date"].dt.to_period("M").astype(str)

    for column in ["income_amount", "expense_amount"]:
        data[column] = pd.to_numeric(data[column], errors="coerce").fillna(0.0)
    data["net_amount"] = data["income_amount"] - data["expense_amount"]

    for column in ["company_name", "currency", "bank_name", "bank_account", "direction", "major_category", "minor_category", "remark"]:
        data[column] = data[column].fillna("").astype(str).str.strip()

    data["source_file"] = str(source_file)
    data["source_row_number"] = data.index.astype(int) + header_row + 1
    data["transaction_id"] = data.apply(_transaction_id, axis=1)
    return data[
        [
            "transaction_id",
            "transaction_date",
            "month",
            "company_name",
            "currency",
            "bank_name",
            "bank_account",
            "direction",
            "major_category",
            "minor_category",
            "remark",
            "income_amount",
            "expense_amount",
            "net_amount",
            "source_file",
            "source_row_number",
        ]
    ]


def build_report(
    tx: pd.DataFrame,
    target_month: str | None,
    compare_mode: str,
    increase_pct: float,
    decrease_pct: float,
    avg_multiple: float,
    low_avg_ratio: float,
) -> dict:
    tx = tx.copy()
    tx["transaction_date"] = pd.to_datetime(tx["transaction_date"], errors="coerce")
    tx["month"] = tx["transaction_date"].dt.to_period("M").astype(str)
    target = target_month or tx["month"].max()
    target_rows = tx[tx["month"] == target]
    target_max_day = int(target_rows["transaction_date"].dt.day.max()) if not target_rows.empty else None
    analysis_tx = _apply_compare_window(tx, target, target_max_day, compare_mode)

    monthly_summary = build_monthly_summary(analysis_tx)
    group_monthly = build_group_monthly(analysis_tx)
    anomalies = find_anomalies(group_monthly, target, increase_pct, decrease_pct, avg_multiple, low_avg_ratio)
    new_combinations = find_new_combinations(group_monthly, target)
    missing_combinations = find_missing_combinations(group_monthly, target)
    category_rank = build_rank(tx, target, ["major_category"])
    minor_rank = build_rank(tx, target, ["major_category", "minor_category"])
    account_rank = build_rank(tx, target, ["bank_name", "bank_account"])

    return {
        "target_month": target,
        "overview": build_overview(monthly_summary, target, compare_mode, target_max_day),
        "monthly_summary": monthly_summary,
        "group_monthly": group_monthly,
        "anomalies": anomalies,
        "new_combinations": new_combinations,
        "missing_combinations": missing_combinations,
        "category_rank": category_rank,
        "minor_rank": minor_rank,
        "account_rank": account_rank,
    }


def build_monthly_summary(tx: pd.DataFrame) -> pd.DataFrame:
    summary = (
        tx.groupby("month", as_index=False)[AMOUNT_COLUMNS]
        .sum()
        .sort_values("month")
    )
    for column in AMOUNT_COLUMNS:
        summary[f"{column}_mom_change"] = summary[column].pct_change()
        summary[f"{column}_avg_3m"] = summary[column].shift(1).rolling(3, min_periods=1).mean()
        summary[f"{column}_avg_6m"] = summary[column].shift(1).rolling(6, min_periods=1).mean()
    return summary


def build_group_monthly(tx: pd.DataFrame) -> pd.DataFrame:
    grouped = (
        tx.groupby([*DIMENSIONS, "month"], as_index=False)[AMOUNT_COLUMNS]
        .sum()
        .sort_values([*DIMENSIONS, "month"])
    )
    for column in AMOUNT_COLUMNS:
        grouped[f"{column}_prev_month"] = grouped.groupby(DIMENSIONS)[column].shift(1)
        grouped[f"{column}_mom_change"] = (grouped[column] - grouped[f"{column}_prev_month"]) / grouped[f"{column}_prev_month"].abs().replace(0, pd.NA)
        grouped[f"{column}_avg_3m"] = grouped.groupby(DIMENSIONS)[column].transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())
        grouped[f"{column}_avg_6m"] = grouped.groupby(DIMENSIONS)[column].transform(lambda s: s.shift(1).rolling(6, min_periods=1).mean())
    return grouped


def build_overview(monthly_summary: pd.DataFrame, target: str, compare_mode: str, target_max_day: int | None) -> pd.DataFrame:
    current = monthly_summary[monthly_summary["month"] == target]
    if current.empty:
        return pd.DataFrame([{"metric": "target_month", "value": target}])
    row = current.iloc[0]
    records = [
        {"metric": "target_month", "value": target},
        {"metric": "compare_mode", "value": compare_mode},
        {"metric": "compare_day_cutoff", "value": target_max_day},
        {"metric": "本月收入金额", "value": row["income_amount"]},
        {"metric": "本月支出金额", "value": row["expense_amount"]},
        {"metric": "净流入", "value": row["net_amount"]},
        {"metric": "收入环比变化", "value": row.get("income_amount_mom_change")},
        {"metric": "支出环比变化", "value": row.get("expense_amount_mom_change")},
        {"metric": "净流入环比变化", "value": row.get("net_amount_mom_change")},
        {"metric": "收入近3月均值", "value": row.get("income_amount_avg_3m")},
        {"metric": "收入近6月均值", "value": row.get("income_amount_avg_6m")},
        {"metric": "支出近3月均值", "value": row.get("expense_amount_avg_3m")},
        {"metric": "支出近6月均值", "value": row.get("expense_amount_avg_6m")},
    ]
    return pd.DataFrame(records)


def _apply_compare_window(tx: pd.DataFrame, target: str, target_max_day: int | None, compare_mode: str) -> pd.DataFrame:
    if compare_mode == "full-month" or target_max_day is None:
        return tx.copy()
    filtered = tx[(tx["month"] == target) | (tx["transaction_date"].dt.day <= target_max_day)].copy()
    return filtered


def build_rank(tx: pd.DataFrame, target: str, dimensions: list[str]) -> pd.DataFrame:
    current = tx[tx["month"] == target]
    if current.empty:
        return pd.DataFrame(columns=[*dimensions, *AMOUNT_COLUMNS])
    return (
        current.groupby(dimensions, as_index=False)[AMOUNT_COLUMNS]
        .sum()
        .sort_values("net_amount", key=lambda s: s.abs(), ascending=False)
    )


def find_anomalies(
    group_monthly: pd.DataFrame,
    target: str,
    increase_pct: float,
    decrease_pct: float,
    avg_multiple: float,
    low_avg_ratio: float,
) -> pd.DataFrame:
    current = group_monthly[group_monthly["month"] == target].copy()
    records = []
    for amount_column in AMOUNT_COLUMNS:
        for _, row in current.iterrows():
            current_value = float(row.get(amount_column) or 0)
            prev = row.get(f"{amount_column}_prev_month")
            avg_3m = row.get(f"{amount_column}_avg_3m")
            mom = row.get(f"{amount_column}_mom_change")
            reasons = []
            if pd.notna(mom) and mom >= increase_pct:
                reasons.append("环比异常增长")
            if pd.notna(mom) and mom <= decrease_pct:
                reasons.append("环比异常减少")
            if pd.notna(avg_3m) and abs(avg_3m) > 0:
                ratio = abs(current_value) / abs(avg_3m)
                if ratio >= avg_multiple:
                    reasons.append("高于近3月均值阈值")
                elif ratio <= low_avg_ratio:
                    reasons.append("低于近3月均值阈值")
            if not reasons:
                continue
            records.append(
                {
                    **{dimension: row[dimension] for dimension in DIMENSIONS},
                    "month": target,
                    "metric": amount_column,
                    "current_value": current_value,
                    "previous_month_value": prev,
                    "mom_change": mom,
                    "avg_3m": avg_3m,
                    "reason": ",".join(reasons),
                }
            )
    return pd.DataFrame(records)


def find_new_combinations(group_monthly: pd.DataFrame, target: str) -> pd.DataFrame:
    current_keys = group_monthly[group_monthly["month"] == target][DIMENSIONS].drop_duplicates()
    history_keys = group_monthly[group_monthly["month"] < target][DIMENSIONS].drop_duplicates()
    if current_keys.empty:
        return pd.DataFrame(columns=[*DIMENSIONS, "status"])
    merged = current_keys.merge(history_keys, on=DIMENSIONS, how="left", indicator=True)
    result = merged[merged["_merge"] == "left_only"][DIMENSIONS].copy()
    result["status"] = "本月新增组合"
    return result


def find_missing_combinations(group_monthly: pd.DataFrame, target: str) -> pd.DataFrame:
    months = sorted(group_monthly["month"].unique())
    if target not in months:
        return pd.DataFrame(columns=[*DIMENSIONS, "last_seen_month", "status"])
    target_index = months.index(target)
    prior_months = months[max(0, target_index - 3) : target_index]
    if not prior_months:
        return pd.DataFrame(columns=[*DIMENSIONS, "last_seen_month", "status"])

    prior = group_monthly[group_monthly["month"].isin(prior_months)]
    current = group_monthly[group_monthly["month"] == target][DIMENSIONS].drop_duplicates()
    counts = prior.groupby(DIMENSIONS, as_index=False).agg(active_months=("month", "nunique"), last_seen_month=("month", "max"))
    expected = counts[counts["active_months"] >= 2]
    merged = expected.merge(current, on=DIMENSIONS, how="left", indicator=True)
    result = merged[merged["_merge"] == "left_only"][[*DIMENSIONS, "active_months", "last_seen_month"]].copy()
    result["status"] = "近3个月活跃但本月缺失"
    return result


def write_report(report: dict, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        report["overview"].to_excel(writer, sheet_name="总览", index=False)
        report["monthly_summary"].to_excel(writer, sheet_name="按月份趋势", index=False)
        report["category_rank"].to_excel(writer, sheet_name="本月大类排行", index=False)
        report["minor_rank"].to_excel(writer, sheet_name="本月小类排行", index=False)
        report["account_rank"].to_excel(writer, sheet_name="本月账号排行", index=False)
        report["anomalies"].to_excel(writer, sheet_name="异常增长减少", index=False)
        report["new_combinations"].to_excel(writer, sheet_name="本月新增组合", index=False)
        report["missing_combinations"].to_excel(writer, sheet_name="本月缺失组合", index=False)
        report["group_monthly"].to_excel(writer, sheet_name="组合月度明细", index=False)


def _resolve_inputs(inputs: Iterable[str], pattern: str | None) -> list[Path]:
    paths = [Path(item) for item in inputs]
    if pattern:
        paths.extend(Path().glob(pattern) if not Path(pattern).is_absolute() else Path(pattern).parent.glob(Path(pattern).name))
    return sorted({path.resolve() for path in paths if path.exists()})


def _transaction_id(row: pd.Series) -> str:
    parts = [
        row.get("transaction_date").strftime("%Y-%m-%d") if pd.notna(row.get("transaction_date")) else "",
        row.get("company_name", ""),
        row.get("currency", ""),
        row.get("bank_name", ""),
        row.get("bank_account", ""),
        row.get("major_category", ""),
        row.get("minor_category", ""),
        row.get("remark", ""),
        f"{float(row.get('income_amount') or 0):.2f}",
        f"{float(row.get('expense_amount') or 0):.2f}",
        row.get("source_file", ""),
        str(row.get("source_row_number", "")),
    ]
    return "|".join(map(str, parts))


if __name__ == "__main__":
    raise SystemExit(main())
