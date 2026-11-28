"""Backend FastAPI do AutoResume & Job Matcher (``http://localhost:8000``).

Execução:
    python -m app.main            # usa APP_HOST/APP_PORT do .env
    uvicorn app.main:app --reload # desenvolvimento
"""

from __future__ import annotations

import json
import logging
import threading
import time
import traceback
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import ValidationError

from app import database as db
from app import llm_pipeline, renderer, scraper
from app.config import (
    INDEX_HTML_PATH,
    MASTER_RESUME_EXAMPLE_PATH,
    ensure_directories,
    get_config,
    master_resume_exists,
    master_resume_path,
)
from app.schemas import (
    ApplicationCreate,
    ApplicationUpdate,
    LLMSettings,
    LLMSettingsUpdate,
    MasterResume,
    ScanRequest,
)

logger = logging.getLogger("autoresume")


# --------------------------------------------------------------------------- #
# Estado da varredura em background
# --------------------------------------------------------------------------- #
class ScanState:
    """Progresso da varredura (coleta + triagem), lido via polling pela UI."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.reset()

    def reset(self) -> None:
        self.running = False
        self.phase = "ocioso"
        self.started_at: str | None = None
        self.finished_at: str | None = None
        self.total = 0
        self.done = 0
        self.created = 0
        self.skipped = 0
        self.errors = 0
        self.triaged = 0
        self.approved = 0
        self.log: list[str] = []
        self._stop.clear()

    def add_log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self.log.append(f"[{stamp}] {message}")
            self.log = self.log[-300:]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            percent = round(100 * self.done / self.total) if self.total else (100 if self.finished_at else 0)
            return {
                "running": self.running, "phase": self.phase, "started_at": self.started_at,
                "finished_at": self.finished_at, "total": self.total, "done": self.done,
                "percent": percent, "created": self.created, "skipped": self.skipped,
                "errors": self.errors, "triaged": self.triaged, "approved": self.approved,
                "log": list(self.log[-80:]),
            }

    def request_stop(self) -> None:
        self._stop.set()

    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()


scan_state = ScanState()
_generation_lock = threading.Lock()
_generating: set[int] = set()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _run_scan(request: ScanRequest) -> None:
    state = scan_state
    try:
        settings = db.get_settings()
        search_urls = list(request.search_urls)
        if request.use_saved_search_urls:
            search_urls += [u for u in settings.search_urls if u not in search_urls]

        state.phase = "coletando"
        state.total = len(request.urls) + len(search_urls)
        state.add_log(f"Iniciando coleta: {len(request.urls)} URL(s) direta(s), {len(search_urls)} busca(s).")

        def on_progress(message: str, result: scraper.IngestResult | None) -> None:
            state.add_log(message)
            if result is None:
                if "links encontrados" in message:
                    try:
                        state.total += int(message.split()[0])
                    except ValueError:
                        pass
                    state.done += 1
                return
            state.done += 1
            if result.error:
                state.errors += 1
            elif result.created:
                state.created += 1
            else:
                state.skipped += 1

        results = scraper.run_async(
            scraper.ingest_batch(
                request.urls, search_urls,
                max_links_per_search=request.max_links_per_search,
                progress=on_progress, should_stop=lambda: state.stop_requested,
            )
        )
        state.done = state.total

        if request.run_triage and not master_resume_exists():
            state.add_log(
                "Triagem pulada: cadastre seu currículo mestre na aba 'Currículo mestre'. "
                "As vagas coletadas ficam como 'Nova' e podem ser triadas depois."
            )
        elif request.run_triage and not state.stop_requested:
            pending_ids = [r.job_id for r in results if r.job_id and r.created]
            pending_ids += [j["id"] for j in db.list_jobs(status="nova", archived=False) if j["id"] not in pending_ids]
            state.phase = "triando"
            state.total, state.done = len(pending_ids), 0
            state.add_log(f"Triagem de {len(pending_ids)} vaga(s) com {settings.triage_model}.")
            for job_id in pending_ids:
                if state.stop_requested:
                    state.add_log("Triagem interrompida pelo usuário.")
                    break
                job = llm_pipeline.triage_and_store(job_id, settings)
                state.done += 1
                if job and job.get("status") in ("aprovada", "descartada"):
                    state.triaged += 1
                    if job["status"] == "aprovada":
                        state.approved += 1
                    state.add_log(
                        f"Vaga #{job_id} '{job.get('title')}' — score {job.get('score')}% ({job['status']})"
                        f" via {job.get('triage_model')}"
                    )
                else:
                    state.errors += 1
                    state.add_log(f"Vaga #{job_id}: erro na triagem — {(job or {}).get('error')}")
        state.phase = "concluido"
        state.add_log("Varredura concluída.")
    except Exception as exc:  # nunca deixar a thread morrer sem registrar
        logger.exception("Falha na varredura")
        state.phase = "erro"
        state.add_log(f"Erro inesperado: {exc}")
        state.add_log(traceback.format_exc(limit=3))
    finally:
        state.running = False
        state.finished_at = _now()


# --------------------------------------------------------------------------- #
# App
# --------------------------------------------------------------------------- #
@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_directories()
    db.init_db()
    yield


app = FastAPI(title="AutoResume & Job Matcher", version="1.0.0", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index() -> HTMLResponse:
    if not INDEX_HTML_PATH.is_file():
        raise HTTPException(500, "templates/index.html não encontrado.")
    return HTMLResponse(INDEX_HTML_PATH.read_text(encoding="utf-8"))


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "latex": renderer.latex_status(),
        "master_resume": {"exists": master_resume_exists()},
        "time": _now(),
    }


@app.get("/api/stats")
def stats() -> dict[str, Any]:
    return db.job_stats()


# ---------------------------- Varredura ------------------------------------ #
@app.post("/api/scan", status_code=202)
def start_scan(request: ScanRequest) -> dict[str, Any]:
    if scan_state.running:
        raise HTTPException(409, "Já existe uma varredura em andamento.")
    has_saved = request.use_saved_search_urls and db.get_settings().search_urls
    if not request.urls and not request.search_urls and not has_saved:
        if not (request.run_triage and db.list_jobs(status="nova", limit=1)):
            raise HTTPException(400, "Informe ao menos uma URL de vaga ou de busca.")
    scan_state.reset()
    scan_state.running = True
    scan_state.started_at = _now()
    threading.Thread(target=_run_scan, args=(request,), daemon=True, name="scan").start()
    return scan_state.snapshot()


@app.get("/api/scan/status")
def scan_status() -> dict[str, Any]:
    return scan_state.snapshot()


@app.post("/api/scan/stop")
def stop_scan() -> dict[str, Any]:
    if scan_state.running:
        scan_state.request_stop()
        scan_state.add_log("Parada solicitada; finalizando item atual...")
    return scan_state.snapshot()


# ------------------------------ Vagas -------------------------------------- #
def _job_or_404(job_id: int, include_markdown: bool = True) -> dict:
    job = db.get_job(job_id, include_markdown=include_markdown)
    if job is None:
        raise HTTPException(404, f"Vaga #{job_id} não encontrada.")
    return job


@app.get("/api/jobs")
def list_jobs(
    status: str | None = None,
    min_score: int | None = Query(default=None, ge=0, le=100),
    max_score: int | None = Query(default=None, ge=0, le=100),
    q: str | None = None,
    archived: bool = False,
    limit: int = Query(default=300, ge=1, le=2000),
) -> list[dict]:
    return db.list_jobs(
        status=status or None, min_score=min_score, max_score=max_score,
        search=q or None, archived=archived, limit=limit,
    )


@app.post("/api/jobs/manual", status_code=201)
def add_manual_job(payload: dict = Body(...)) -> dict:
    """Cadastra uma vaga colando o texto (para páginas que exigem login)."""
    text = str(payload.get("markdown") or "").strip()
    if len(text) < scraper.MIN_MARKDOWN_CHARS:
        raise HTTPException(400, f"Texto muito curto (mínimo {scraper.MIN_MARKDOWN_CHARS} caracteres).")
    markdown = scraper.clean_markdown(text)
    url = (payload.get("url") or "").strip() or None
    job_id, created = db.insert_job(
        content_hash=scraper.content_hash(markdown), markdown=markdown,
        url=scraper.normalize_url(url) if url else None, source="colado", title=payload.get("title"),
    )
    job = db.get_job(job_id, include_markdown=False)
    return {"created": created, "job": job}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: int) -> dict:
    job = _job_or_404(job_id)
    job["application"] = db.get_application_by_job(job_id)
    return job


@app.post("/api/jobs/{job_id}/archive")
def archive_job(job_id: int) -> dict:
    _job_or_404(job_id, False)
    return db.update_job(job_id, archived=True)  # type: ignore[return-value]


@app.post("/api/jobs/{job_id}/unarchive")
def unarchive_job(job_id: int) -> dict:
    _job_or_404(job_id, False)
    return db.update_job(job_id, archived=False)  # type: ignore[return-value]


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: int) -> dict:
    if not db.delete_job(job_id):
        raise HTTPException(404, f"Vaga #{job_id} não encontrada.")
    return {"deleted": job_id}


@app.post("/api/jobs/{job_id}/triage")
def retriage_job(job_id: int) -> dict:
    _job_or_404(job_id, False)
    job = llm_pipeline.triage_and_store(job_id)
    if job.get("status") == "erro":
        raise HTTPException(502, job.get("error") or "Falha na triagem.")
    return job


@app.post("/api/jobs/{job_id}/generate")
def generate_resume(job_id: int, force: bool = False) -> dict:
    """Estágio B síncrono (roda no threadpool do FastAPI; pode levar ~30-90s)."""
    _job_or_404(job_id, False)
    with _generation_lock:
        if job_id in _generating:
            raise HTTPException(409, "Geração já em andamento para esta vaga.")
        _generating.add(job_id)
    try:
        outcome = llm_pipeline.generate_for_job(job_id, force=force)
    except llm_pipeline.LLMError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        logger.exception("Falha na geração da vaga %s", job_id)
        raise HTTPException(502, f"Falha ao gerar currículo: {exc.__class__.__name__}: {exc}") from exc
    finally:
        with _generation_lock:
            _generating.discard(job_id)
    return outcome.as_dict()


def _artifact_path(job_id: int, column: str) -> Path:
    application = db.get_application_by_job(job_id)
    raw = (application or {}).get(column)
    if not raw:
        raise HTTPException(404, "Arquivo ainda não gerado para esta vaga.")
    path = Path(raw).resolve()
    outputs = get_config().outputs_dir.resolve()
    if outputs not in path.parents or not path.is_file():
        raise HTTPException(404, "Arquivo não encontrado.")
    return path


@app.get("/api/jobs/{job_id}/pdf")
def get_pdf(job_id: int, download: bool = False):
    path = _artifact_path(job_id, "pdf_path")
    job = db.get_job(job_id, include_markdown=False) or {}
    filename = f"curriculo_{renderer.slugify(job.get('company') or job.get('title') or str(job_id))}.pdf"
    disposition = "attachment" if download else "inline"
    return FileResponse(path, media_type="application/pdf", filename=filename, content_disposition_type=disposition)


@app.get("/api/jobs/{job_id}/diff", response_class=PlainTextResponse)
def get_diff(job_id: int) -> PlainTextResponse:
    path = _artifact_path(job_id, "diff_path")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")


@app.get("/api/jobs/{job_id}/tex")
def get_tex(job_id: int):
    path = _artifact_path(job_id, "tex_path")
    return FileResponse(path, media_type="application/x-tex", filename=path.name)


# --------------------------- Candidaturas ---------------------------------- #
@app.get("/api/applications")
def list_applications(status: str | None = None) -> list[dict]:
    return db.list_applications(status=status or None)


@app.post("/api/applications", status_code=201)
def create_application(payload: ApplicationCreate) -> dict:
    _job_or_404(payload.job_id, False)
    return db.upsert_application(payload.job_id, notes=payload.notes or None)


@app.patch("/api/applications/{app_id}")
def update_application(app_id: int, payload: ApplicationUpdate) -> dict:
    if db.get_application(app_id) is None:
        raise HTTPException(404, f"Candidatura #{app_id} não encontrada.")
    return db.update_application(app_id, status=payload.status, notes=payload.notes)  # type: ignore[return-value]


@app.delete("/api/applications/{app_id}")
def delete_application(app_id: int) -> dict:
    if not db.delete_application(app_id):
        raise HTTPException(404, f"Candidatura #{app_id} não encontrada.")
    return {"deleted": app_id}


# --------------------------- Configurações --------------------------------- #
@app.get("/api/settings")
def get_settings() -> dict:
    return db.get_settings().masked()


@app.put("/api/settings")
def put_settings(update: LLMSettingsUpdate) -> dict:
    if update.search_urls is not None:
        invalid = [u for u in update.search_urls if not u.lower().startswith(("http://", "https://"))]
        if invalid:
            raise HTTPException(422, f"URLs de busca inválidas: {', '.join(invalid)}")
    return db.update_settings(update).masked()


def _test_gemini(settings: LLMSettings) -> dict:
    if not settings.gemini_api_key:
        return {"ok": False, "message": "Chave do Gemini não configurada."}
    model = settings.triage_model.split("/", 1)[-1]
    response = httpx.get(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
        headers={"x-goog-api-key": settings.gemini_api_key}, timeout=15,
    )
    if response.status_code == 200:
        return {"ok": True, "message": f"Gemini OK — modelo {model} disponível."}
    return {"ok": False, "message": f"Gemini respondeu HTTP {response.status_code}: {response.text[:300]}"}


def _test_ollama(settings: LLMSettings) -> dict:
    base = settings.ollama_api_base.rstrip("/")
    response = httpx.get(f"{base}/api/tags", timeout=5)
    response.raise_for_status()
    names = [m.get("name", "") for m in response.json().get("models", [])]
    wanted = settings.fallback_model.split("/", 1)[-1]
    if any(name == wanted or name.split(":")[0] == wanted for name in names):
        return {"ok": True, "message": f"Ollama OK — {wanted} instalado."}
    return {
        "ok": False,
        "message": f"Ollama acessível, mas o modelo {wanted} não está instalado. Rode: ollama pull {wanted}",
        "models": names,
    }


def _test_anthropic(settings: LLMSettings) -> dict:
    if not settings.anthropic_api_key:
        return {"ok": False, "message": "Chave da Anthropic não configurada."}
    model = settings.rewrite_model.split("/", 1)[-1]
    response = httpx.get(
        f"https://api.anthropic.com/v1/models/{model}",
        headers={"x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01"},
        timeout=15,
    )
    if response.status_code == 200:
        return {"ok": True, "message": f"Anthropic OK — modelo {model} disponível."}
    return {"ok": False, "message": f"Anthropic respondeu HTTP {response.status_code}: {response.text[:300]}"}


@app.post("/api/settings/test/{provider}")
def test_connection(provider: str) -> dict:
    testers = {"gemini": _test_gemini, "ollama": _test_ollama, "anthropic": _test_anthropic}
    tester = testers.get(provider)
    if tester is None:
        raise HTTPException(404, "Provedor desconhecido (use gemini, ollama ou anthropic).")
    started = time.perf_counter()
    try:
        result = tester(db.get_settings())
    except httpx.HTTPError as exc:
        result = {"ok": False, "message": f"Sem conexão: {exc.__class__.__name__}: {exc}"}
    result["latency_ms"] = round((time.perf_counter() - started) * 1000)
    return result


# -------------------------- Currículo Mestre ------------------------------- #
@app.get("/api/master-resume")
def get_master_resume() -> dict:
    path = master_resume_path()
    if not path.is_file():
        raise HTTPException(
            404,
            {"missing": True, "message": "Currículo mestre ainda não cadastrado. Comece pelo modelo de exemplo."},
        )
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/master-resume/example")
def get_master_resume_example() -> dict:
    """Modelo fictício para a pessoa preencher com os próprios dados."""
    return json.loads(MASTER_RESUME_EXAMPLE_PATH.read_text(encoding="utf-8"))


def _validate_master(payload: Any) -> MasterResume:
    try:
        return MasterResume.model_validate(payload)
    except ValidationError as exc:
        errors = [
            {"loc": ".".join(str(p) for p in err["loc"]), "msg": err["msg"]} for err in exc.errors()
        ]
        raise HTTPException(422, {"message": "Currículo mestre inválido.", "errors": errors}) from exc


@app.post("/api/master-resume/validate")
def validate_master_resume(payload: Any = Body(...)) -> dict:
    master = _validate_master(payload)
    return {
        "valid": True,
        "experiences": len(master.experiences),
        "projects": len(master.projects),
        "skills": len(master.skills_inventory.all_skills()),
    }


@app.put("/api/master-resume")
def put_master_resume(payload: Any = Body(...)) -> dict:
    master = _validate_master(payload)
    if _looks_like_example(master):
        raise HTTPException(
            422,
            {"message": "Substitua os dados do modelo de exemplo pelos seus antes de salvar.",
             "errors": [{"loc": "personal_info", "msg": "nome ou e-mail ainda são os do modelo de exemplo"}]},
        )
    path = master_resume_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name(path.stem + ".backup.json")
    if path.is_file():
        backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(master.model_dump(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return {"saved": True, "backup": backup.name if backup.exists() else None}


def _looks_like_example(master: MasterResume) -> bool:
    """Impede salvar o modelo fictício como se fosse o currículo real."""
    example = json.loads(MASTER_RESUME_EXAMPLE_PATH.read_text(encoding="utf-8"))["personal_info"]
    info = master.personal_info
    return info.name == example["name"] or info.email == example["email"]


def run() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = get_config()
    uvicorn.run("app.main:app", host=cfg.app_host, port=cfg.app_port, reload=False)


if __name__ == "__main__":
    run()
