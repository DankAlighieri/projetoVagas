"""Configuração central e caminhos portáveis (Linux / Windows).

Todos os módulos devem importar caminhos daqui em vez de montar strings com
"/" ou "\\". Os caminhos são resolvidos a partir da raiz do projeto via
``pathlib.Path``, de modo que o app funciona igual em qualquer SO e em
qualquer diretório de trabalho.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

# --------------------------------------------------------------------------- #
# Caminhos base
# --------------------------------------------------------------------------- #
BASE_DIR: Path = Path(__file__).resolve().parent.parent
APP_DIR: Path = BASE_DIR / "app"
TEMPLATES_DIR: Path = BASE_DIR / "templates"
DATA_DIR: Path = BASE_DIR / "data"
OUTPUTS_DIR_DEFAULT: Path = BASE_DIR / "outputs"

ENV_FILE: Path = BASE_DIR / ".env"
MASTER_RESUME_DEFAULT_PATH: Path = DATA_DIR / "master_resume.json"  # dados pessoais: fora do Git
MASTER_RESUME_EXAMPLE_PATH: Path = DATA_DIR / "master_resume.example.json"  # modelo fictício versionado
RESUME_TEMPLATE_PATH: Path = TEMPLATES_DIR / "resume_template.tex.j2"
INDEX_HTML_PATH: Path = TEMPLATES_DIR / "index.html"
DATABASE_PATH_DEFAULT: Path = DATA_DIR / "autoresume.db"


def _load_env_file(env_path: Path = ENV_FILE) -> None:
    """Carrega o ``.env`` com python-dotenv; se indisponível, usa um parser mínimo.

    Variáveis já definidas no ambiente nunca são sobrescritas.
    """
    if not env_path.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    else:
        load_dotenv(env_path, override=False, encoding="utf-8")


def _resolve_path(value: str | None, default: Path) -> Path:
    """Converte um caminho vindo do ``.env`` (relativo à raiz ou absoluto) em ``Path``."""
    if not value:
        return default
    candidate = Path(value).expanduser()
    return candidate if candidate.is_absolute() else (BASE_DIR / candidate).resolve()


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class AppConfig:
    """Valores de configuração iniciais lidos do ambiente.

    Observação: em tempo de execução, as configurações editáveis pela UI
    (chaves, modelos, score mínimo) passam a ser persistidas na tabela
    ``settings`` do SQLite; estes valores servem como padrão/semente.
    """

    gemini_api_key: str
    anthropic_api_key: str
    ollama_api_base: str
    triage_model: str
    fallback_model: str
    rewrite_model: str
    triage_rate_limit_seconds: float
    min_score: int
    max_hallucination_retries: int
    app_host: str
    app_port: int
    database_path: Path
    outputs_dir: Path
    master_resume_path: Path
    pdflatex_bin: str


@lru_cache(maxsize=1)
def get_config() -> AppConfig:
    """Retorna a configuração (carregada uma única vez por processo)."""
    _load_env_file()
    return AppConfig(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        ollama_api_base=os.getenv("OLLAMA_API_BASE", "http://localhost:11434").strip(),
        triage_model=os.getenv("TRIAGE_MODEL", "gemini/gemini-2.5-flash").strip(),
        fallback_model=os.getenv("FALLBACK_MODEL", "ollama/qwen2.5:7b").strip(),
        rewrite_model=os.getenv("REWRITE_MODEL", "anthropic/claude-sonnet-5-5").strip(),
        triage_rate_limit_seconds=_env_float("TRIAGE_RATE_LIMIT_SECONDS", 4.0),
        min_score=max(0, min(100, _env_int("MIN_SCORE", 65))),
        max_hallucination_retries=max(0, _env_int("MAX_HALLUCINATION_RETRIES", 2)),
        app_host=os.getenv("APP_HOST", "127.0.0.1").strip(),
        app_port=_env_int("APP_PORT", 8000),
        database_path=_resolve_path(os.getenv("DATABASE_PATH"), DATABASE_PATH_DEFAULT),
        outputs_dir=_resolve_path(os.getenv("OUTPUTS_DIR"), OUTPUTS_DIR_DEFAULT),
        master_resume_path=_resolve_path(os.getenv("MASTER_RESUME_PATH"), MASTER_RESUME_DEFAULT_PATH),
        pdflatex_bin=os.getenv("PDFLATEX_BIN", "pdflatex").strip() or "pdflatex",
    )


def ensure_directories() -> None:
    """Cria (se necessário) os diretórios de trabalho do app."""
    config = get_config()
    for directory in (TEMPLATES_DIR, DATA_DIR, config.outputs_dir, config.database_path.parent):
        directory.mkdir(parents=True, exist_ok=True)


def job_output_dir(job_id: int | str) -> Path:
    """Diretório de saída (PDF + diff_report.md) de uma vaga específica."""
    safe_id = "".join(ch for ch in str(job_id) if ch.isalnum() or ch in "-_") or "job"
    path = get_config().outputs_dir / f"job_{safe_id}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def master_resume_path() -> Path:
    """Caminho do currículo mestre da pessoa que usa o app (configurável por MASTER_RESUME_PATH)."""
    return get_config().master_resume_path


def master_resume_exists() -> bool:
    return master_resume_path().is_file()
