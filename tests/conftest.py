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
# Os testes usam SEMPRE o currículo fictício (cópia temporária), nunca o currículo real.
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
_MASTER_COPY = _TMP / "master_resume.json"
_MASTER_COPY.write_bytes((ROOT_DIR / "data" / "master_resume.example.json").read_bytes())
os.environ["MASTER_RESUME_PATH"] = str(_MASTER_COPY)


from app import database  # noqa: E402
from app.schemas import MasterResume  # noqa: E402
from app.config import master_resume_path  # noqa: E402


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "test.db"
    database.init_db(path)
    return path


@pytest.fixture(scope="session")
def master() -> MasterResume:
    return MasterResume.model_validate_json(master_resume_path().read_text(encoding="utf-8"))
