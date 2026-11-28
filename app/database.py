"""Camada de persistência SQLite (stdlib ``sqlite3``).

Tabelas:
* ``jobs``         — vagas coletadas (Markdown limpo, hash SHA-256, extração, score).
* ``applications`` — vagas inscritas (status do pipeline, anotações, PDF enviado).
* ``settings``     — configurações chave/valor (chaves de API, modelos, score mínimo).

Cada função abre e fecha a própria conexão, o que torna o módulo seguro para
uso a partir de threads de background do FastAPI.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import get_config
from app.schemas import (
    APPLICATION_STATUSES,
    JOB_STATUSES,
    MASK,
    LLMSettings,
    LLMSettingsUpdate,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS jobs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    content_hash   TEXT    NOT NULL UNIQUE,
    url            TEXT,
    source         TEXT    NOT NULL DEFAULT 'manual',
    title          TEXT,
    company        TEXT,
    location       TEXT,
    markdown       TEXT    NOT NULL,
    posting_json   TEXT,
    match_json     TEXT,
    score          INTEGER,
    status         TEXT    NOT NULL DEFAULT 'nova',
    error          TEXT,
    triage_model   TEXT,
    archived       INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT    NOT NULL,
    updated_at     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status   ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_score    ON jobs(score);
CREATE INDEX IF NOT EXISTS idx_jobs_url      ON jobs(url);

CREATE TABLE IF NOT EXISTS applications (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id         INTEGER NOT NULL UNIQUE REFERENCES jobs(id) ON DELETE CASCADE,
    status         TEXT    NOT NULL DEFAULT 'a_enviar',
    notes          TEXT    NOT NULL DEFAULT '',
    tailored_json  TEXT,
    audit_json     TEXT,
    tex_path       TEXT,
    pdf_path       TEXT,
    diff_path      TEXT,
    applied_at     TEXT,
    created_at     TEXT    NOT NULL,
    updated_at     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_app_status ON applications(status);

CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

JOB_JSON_COLUMNS = ("posting_json", "match_json")
APP_JSON_COLUMNS = ("tailored_json", "audit_json")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _db_path(db_path: Path | None = None) -> Path:
    return db_path or get_config().database_path


@contextmanager
def connect(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    path = _db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> None:
    """Cria as tabelas (idempotente) e semeia ``settings`` a partir do ``.env``."""
    with connect(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        existing = {row["key"] for row in conn.execute("SELECT key FROM settings")}
        defaults = _settings_from_env()
        now = _now()
        for key, value in defaults.model_dump().items():
            if key not in existing:
                conn.execute(
                    "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, json.dumps(value, ensure_ascii=False), now),
                )


def _row_to_dict(row: sqlite3.Row | None, json_columns: tuple[str, ...]) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for column in json_columns:
        if column in data:
            raw = data[column]
            data[column.removesuffix("_json")] = json.loads(raw) if raw else None
            del data[column]
    if "archived" in data:
        data["archived"] = bool(data["archived"])
    return data


def _dumps(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
def _settings_from_env() -> LLMSettings:
    cfg = get_config()
    return LLMSettings(
        gemini_api_key=cfg.gemini_api_key,
        anthropic_api_key=cfg.anthropic_api_key,
        ollama_api_base=cfg.ollama_api_base,
        triage_model=cfg.triage_model,
        fallback_model=cfg.fallback_model,
        rewrite_model=cfg.rewrite_model,
        triage_rate_limit_seconds=cfg.triage_rate_limit_seconds,
        min_score=cfg.min_score,
        max_hallucination_retries=cfg.max_hallucination_retries,
    )


def get_settings(db_path: Path | None = None) -> LLMSettings:
    with connect(db_path) as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    stored = {row["key"]: json.loads(row["value"]) for row in rows}
    known = {k: v for k, v in stored.items() if k in LLMSettings.model_fields}
    base = _settings_from_env().model_dump()
    base.update(known)
    return LLMSettings.model_validate(base)


def update_settings(update: LLMSettingsUpdate, db_path: Path | None = None) -> LLMSettings:
    """Aplica atualização parcial. Valores com a máscara (``••••``) mantêm a chave atual."""
    current = get_settings(db_path).model_dump()
    changes: dict[str, Any] = {}
    for key, value in update.model_dump(exclude_unset=True).items():
        if value is None:
            continue
        if key in ("gemini_api_key", "anthropic_api_key") and MASK in str(value):
            continue
        changes[key] = value
    merged = LLMSettings.model_validate({**current, **changes})
    now = _now()
    with connect(db_path) as conn:
        for key in changes:
            conn.execute(
                "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (key, json.dumps(getattr(merged, key), ensure_ascii=False), now),
            )
    return merged


# --------------------------------------------------------------------------- #
# jobs
# --------------------------------------------------------------------------- #
def get_job_by_hash(content_hash: str, db_path: Path | None = None) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE content_hash = ?", (content_hash,)).fetchone()
    return _row_to_dict(row, JOB_JSON_COLUMNS)


def get_job_by_url(url: str, db_path: Path | None = None) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE url = ? ORDER BY id DESC LIMIT 1", (url,)
        ).fetchone()
    return _row_to_dict(row, JOB_JSON_COLUMNS)


def insert_job(
    *,
    content_hash: str,
    markdown: str,
    url: str | None = None,
    source: str = "manual",
    title: str | None = None,
    db_path: Path | None = None,
) -> tuple[int, bool]:
    """Insere uma vaga. Retorna ``(job_id, created)``; ``created=False`` se o hash já existia."""
    now = _now()
    with connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO jobs (content_hash, url, source, title, markdown, status, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'nova', ?, ?)",
            (content_hash, url, source, title, markdown, now, now),
        )
        if cursor.rowcount:
            return int(cursor.lastrowid), True
        row = conn.execute("SELECT id FROM jobs WHERE content_hash = ?", (content_hash,)).fetchone()
        return int(row["id"]), False


def get_job(job_id: int, db_path: Path | None = None, include_markdown: bool = True) -> dict | None:
    columns = "*" if include_markdown else _job_columns_without_markdown()
    with connect(db_path) as conn:
        row = conn.execute(f"SELECT {columns} FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_dict(row, JOB_JSON_COLUMNS)


def _job_columns_without_markdown() -> str:
    return (
        "id, content_hash, url, source, title, company, location, posting_json, match_json, "
        "score, status, error, triage_model, archived, created_at, updated_at"
    )


def list_jobs(
    *,
    status: str | None = None,
    min_score: int | None = None,
    max_score: int | None = None,
    search: str | None = None,
    archived: bool | None = False,
    limit: int = 500,
    offset: int = 0,
    db_path: Path | None = None,
) -> list[dict]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("j.status = ?")
        params.append(status)
    if min_score is not None:
        clauses.append("j.score >= ?")
        params.append(min_score)
    if max_score is not None:
        clauses.append("j.score <= ?")
        params.append(max_score)
    if archived is not None:
        clauses.append("j.archived = ?")
        params.append(int(archived))
    if search:
        clauses.append("(j.title LIKE ? OR j.company LIKE ? OR j.location LIKE ? OR j.url LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like, like])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    cols = ", ".join(f"j.{c.strip()}" for c in _job_columns_without_markdown().split(","))
    sql = (
        f"SELECT {cols}, a.id AS application_id, a.status AS application_status, "
        f"a.pdf_path AS pdf_path, a.diff_path AS diff_path "
        f"FROM jobs j LEFT JOIN applications a ON a.job_id = j.id {where} "
        f"ORDER BY COALESCE(j.score, -1) DESC, j.id DESC LIMIT ? OFFSET ?"
    )
    params.extend([limit, offset])
    with connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(row, JOB_JSON_COLUMNS) for row in rows]  # type: ignore[misc]


_JOB_UPDATABLE = {
    "url", "source", "title", "company", "location", "markdown", "posting_json",
    "match_json", "score", "status", "error", "triage_model", "archived",
}


def update_job(job_id: int, db_path: Path | None = None, **fields: Any) -> dict | None:
    if "posting" in fields:
        fields["posting_json"] = _dumps(fields.pop("posting"))
    if "match" in fields:
        fields["match_json"] = _dumps(fields.pop("match"))
    unknown = set(fields) - _JOB_UPDATABLE
    if unknown:
        raise ValueError(f"Campos inválidos para jobs: {sorted(unknown)}")
    if "status" in fields and fields["status"] not in JOB_STATUSES:
        raise ValueError(f"Status de vaga inválido: {fields['status']}")
    if "archived" in fields:
        fields["archived"] = int(bool(fields["archived"]))
    if fields:
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        with connect(db_path) as conn:
            conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", (*fields.values(), job_id))
    return get_job(job_id, db_path)


def delete_job(job_id: int, db_path: Path | None = None) -> bool:
    with connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    return cursor.rowcount > 0


def job_stats(db_path: Path | None = None) -> dict[str, Any]:
    min_score = get_settings(db_path).min_score
    with connect(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM jobs WHERE archived = 0").fetchone()[0]
        by_status = {
            row["status"]: row["n"]
            for row in conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs WHERE archived = 0 GROUP BY status"
            )
        }
        avg = conn.execute(
            "SELECT AVG(score) FROM jobs WHERE archived = 0 AND score IS NOT NULL"
        ).fetchone()[0]
        above = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE archived = 0 AND score >= ?", (min_score,)
        ).fetchone()[0]
        applications = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        archived = conn.execute("SELECT COUNT(*) FROM jobs WHERE archived = 1").fetchone()[0]
    return {
        "total": total,
        "by_status": by_status,
        "average_score": round(avg, 1) if avg is not None else None,
        "above_min_score": above,
        "min_score": min_score,
        "applications": applications,
        "archived": archived,
    }


# --------------------------------------------------------------------------- #
# applications
# --------------------------------------------------------------------------- #
def upsert_application(
    job_id: int,
    *,
    tailored: Any = None,
    audit: Any = None,
    tex_path: str | None = None,
    pdf_path: str | None = None,
    diff_path: str | None = None,
    notes: str | None = None,
    db_path: Path | None = None,
) -> dict:
    """Cria (ou atualiza os artefatos de) a candidatura vinculada a uma vaga."""
    now = _now()
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO applications (job_id, status, notes, created_at, updated_at) "
            "VALUES (?, 'a_enviar', ?, ?, ?) ON CONFLICT(job_id) DO NOTHING",
            (job_id, notes or "", now, now),
        )
        fields: dict[str, Any] = {}
        if tailored is not None:
            fields["tailored_json"] = _dumps(tailored)
        if audit is not None:
            fields["audit_json"] = _dumps(audit)
        for key, value in (("tex_path", tex_path), ("pdf_path", pdf_path), ("diff_path", diff_path)):
            if value is not None:
                fields[key] = value
        if notes is not None:
            fields["notes"] = notes
        if fields:
            fields["updated_at"] = now
            assignments = ", ".join(f"{key} = ?" for key in fields)
            conn.execute(
                f"UPDATE applications SET {assignments} WHERE job_id = ?", (*fields.values(), job_id)
            )
        row = conn.execute("SELECT * FROM applications WHERE job_id = ?", (job_id,)).fetchone()
    return _row_to_dict(row, APP_JSON_COLUMNS)  # type: ignore[return-value]


def get_application(app_id: int, db_path: Path | None = None) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
    return _row_to_dict(row, APP_JSON_COLUMNS)


def get_application_by_job(job_id: int, db_path: Path | None = None) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM applications WHERE job_id = ?", (job_id,)).fetchone()
    return _row_to_dict(row, APP_JSON_COLUMNS)


def list_applications(
    status: str | None = None, db_path: Path | None = None, only_submitted: bool = False
) -> list[dict]:
    clauses, params = [], []
    if status:
        clauses.append("a.status = ?")
        params.append(status)
    if only_submitted:
        clauses.append("a.status != 'a_enviar'")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        "SELECT a.id, a.job_id, a.status, a.notes, a.tex_path, a.pdf_path, a.diff_path, "
        "a.applied_at, a.created_at, a.updated_at, j.title, j.company, j.location, j.url, "
        f"j.score FROM applications a JOIN jobs j ON j.id = a.job_id {where} "
        "ORDER BY a.updated_at DESC"
    )
    with connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def update_application(
    app_id: int, *, status: str | None = None, notes: str | None = None, db_path: Path | None = None
) -> dict | None:
    fields: dict[str, Any] = {}
    if status is not None:
        if status not in APPLICATION_STATUSES:
            raise ValueError(f"Status de candidatura inválido: {status}")
        fields["status"] = status
    if notes is not None:
        fields["notes"] = notes
    if not fields:
        return get_application(app_id, db_path)
    now = _now()
    fields["updated_at"] = now
    assignments = ", ".join(f"{key} = ?" for key in fields)
    with connect(db_path) as conn:
        conn.execute(f"UPDATE applications SET {assignments} WHERE id = ?", (*fields.values(), app_id))
        if status and status != "a_enviar":
            conn.execute(
                "UPDATE applications SET applied_at = COALESCE(applied_at, ?) WHERE id = ?",
                (now, app_id),
            )
    return get_application(app_id, db_path)


def delete_application(app_id: int, db_path: Path | None = None) -> bool:
    with connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM applications WHERE id = ?", (app_id,))
    return cursor.rowcount > 0
