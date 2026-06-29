from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from precheck_engine import BasicValidator, issues_to_dataframe, load_config, read_bank_statement  # noqa: E402


CONFIG_PATH = ROOT / "config" / "bank_statement_rules.json"
UPLOAD_DIR = ROOT / "webapp" / "uploads"
STATIC_DIR = ROOT / "webapp" / "static"

app = FastAPI(title="DataValid_PP Workbench")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

Batch = dict[str, Any]
BATCHES: dict[str, Batch] = {}


class CellUpdate(BaseModel):
    row_id: int
    field: str
    value: Any


class UpdatePayload(BaseModel):
    updates: list[CellUpdate]


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing file name.")
    if not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Only Excel files are supported.")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    batch_id = uuid.uuid4().hex[:12]
    upload_path = UPLOAD_DIR / f"{batch_id}_{Path(file.filename).name}"
    upload_path.write_bytes(await file.read())

    config = load_config(CONFIG_PATH)
    df = read_bank_statement(upload_path, config)
    df = _prepare_dataframe(df)
    BATCHES[batch_id] = {
        "batch_id": batch_id,
        "file_name": file.filename,
        "upload_path": str(upload_path),
        "df": df,
        "issues": [],
    }
    issues = _validate_batch(batch_id)
    return _batch_payload(batch_id, issues)


@app.get("/api/batches/{batch_id}")
def get_batch(batch_id: str) -> dict[str, Any]:
    _require_batch(batch_id)
    return _batch_payload(batch_id, BATCHES[batch_id]["issues"])


@app.post("/api/batches/{batch_id}/validate")
def validate(batch_id: str) -> dict[str, Any]:
    issues = _validate_batch(batch_id)
    return _batch_payload(batch_id, issues)


@app.patch("/api/batches/{batch_id}/rows")
def update_rows(batch_id: str, payload: UpdatePayload) -> dict[str, Any]:
    batch = _require_batch(batch_id)
    df: pd.DataFrame = batch["df"]

    row_lookup = {int(row_id): idx for idx, row_id in enumerate(df["row_id"].tolist())}
    for update in payload.updates:
        if update.row_id not in row_lookup:
            raise HTTPException(status_code=404, detail=f"Unknown row_id: {update.row_id}")
        if update.field not in df.columns:
            raise HTTPException(status_code=400, detail=f"Unknown field: {update.field}")
        df.at[row_lookup[update.row_id], update.field] = "" if update.value is None else str(update.value)

    issues = _validate_batch(batch_id)
    return _batch_payload(batch_id, issues)


def _prepare_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy().reset_index(drop=False).rename(columns={"index": "__source_index"})
    df.insert(0, "row_id", range(1, len(df) + 1))
    for column in df.columns:
        df[column] = df[column].fillna("").astype(str)
    return df


def _validate_batch(batch_id: str) -> list[dict[str, Any]]:
    batch = _require_batch(batch_id)
    config = load_config(CONFIG_PATH)
    validator = BasicValidator(config)
    df = batch["df"].drop(columns=["row_id", "__source_index"], errors="ignore").copy()
    df.index = batch["df"]["__source_index"].astype(int)

    issues = issues_to_dataframe(validator.validate(df)).to_dict(orient="records")
    batch["issues"] = issues
    return issues


def _batch_payload(batch_id: str, issues: list[dict[str, Any]]) -> dict[str, Any]:
    batch = _require_batch(batch_id)
    df: pd.DataFrame = batch["df"]
    visible_columns = [column for column in df.columns if column not in {"__source_index"}]
    rows = df[visible_columns].to_dict(orient="records")

    issue_by_row_id: dict[int, list[dict[str, Any]]] = {}
    source_to_row_id = {
        int(source_index) + int(load_config(CONFIG_PATH)["excel"].get("header_row", 1)) + 1: int(row_id)
        for source_index, row_id in zip(df["__source_index"], df["row_id"])
    }
    for issue in issues:
        row_number = int(issue.get("row_number", 0) or 0)
        row_id = source_to_row_id.get(row_number)
        if row_id is None:
            continue
        normalized = dict(issue)
        normalized["row_id"] = row_id
        issue_by_row_id.setdefault(row_id, []).append(normalized)

    error_rows = len(issue_by_row_id)
    return {
        "batch_id": batch_id,
        "file_name": batch["file_name"],
        "columns": [column for column in visible_columns if column != "row_id"],
        "rows": rows,
        "issues": issues,
        "issues_by_row_id": issue_by_row_id,
        "summary": {
            "total_rows": len(rows),
            "issue_count": len(issues),
            "error_rows": error_rows,
        },
    }


def _require_batch(batch_id: str) -> Batch:
    batch = BATCHES.get(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Unknown batch_id: {batch_id}")
    return batch

