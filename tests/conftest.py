"""Fixtures compartilhadas: banco SQLite isolado por teste."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

# Isola banco e outputs dos testes ANTES de importar o app (get_config é cacheado).
_TMP = Path(tempfile.mkdtemp(prefix="autoresume-tests-"))
os.environ["DATABASE_PATH"] = str(_TMP / "app.db")
os.environ["OUTPUTS_DIR"] = str(_TMP / "outputs")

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
