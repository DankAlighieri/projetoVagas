"""Fixtures compartilhadas: banco SQLite isolado por teste."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import database  # noqa: E402
from app.schemas import MasterResume  # noqa: E402
from app.config import MASTER_RESUME_PATH  # noqa: E402


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "test.db"
    database.init_db(path)
    return path


@pytest.fixture(scope="session")
def master() -> MasterResume:
    return MasterResume.model_validate_json(MASTER_RESUME_PATH.read_text(encoding="utf-8"))
