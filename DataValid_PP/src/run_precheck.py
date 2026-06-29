from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from precheck_engine import BasicValidator, HistoryComparator, issues_to_dataframe, load_config, read_bank_statement


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run bank statement validation.")
    parser.add_argument("--input", required=True, help="Excel file to validate.")
    parser.add_argument("--config", default="config/bank_statement_rules.json", help="Validation config JSON.")
    parser.add_argument("--output", default="output/precheck_issues.xlsx", help="Excel file to write validation issues.")
    parser.add_argument("--sheet", default=None, help="Override sheet name. Default comes from config.")
    parser.add_argument("--db", default="data/precheck_rules.db", help="SQLite database for history comparison.")
    parser.add_argument("--step", choices=["basic", "history", "all"], default="basic", help="Which validation step to run.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config = load_config(args.config)
    df = read_bank_statement(args.input, config, args.sheet)

    issues = []
    if args.step in {"basic", "all"}:
        issues.extend(BasicValidator(config).validate(df))
    if args.step in {"history", "all"}:
        issues.extend(HistoryComparator(args.db, config).compare(df))

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    issue_df = issues_to_dataframe(issues)
    if issue_df.empty:
        issue_df = pd.DataFrame([{"step": args.step, "severity": "OK", "message": "No validation issues found."}])
    issue_df.to_excel(output_path, index=False)

    error_count = sum(1 for issue in issues if issue.severity == "ERROR")
    print(f"Checked file: {args.input}")
    print(f"Step: {args.step}")
    print(f"Rows read: {len(df)}")
    print(f"Issue report: {output_path}")
    print(f"ERROR count: {error_count}")
    return 1 if error_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
