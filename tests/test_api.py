import json

import pytest
from fastapi.testclient import TestClient

from app import database as db
from app.config import MASTER_RESUME_EXAMPLE_PATH
from app.main import app
from app.schemas import MASK


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def test_index_and_health(client):
    r = client.get("/")
    assert r.status_code == 200 and "AutoResume" in r.text and "alpinejs" in r.text
    assert client.get("/api/health").json()["status"] == "ok"


def test_settings_masking_roundtrip(client):
    r = client.put("/api/settings", json={"gemini_api_key": "AIza-secret-0000-1234", "min_score": 70,
                                           "search_urls": ["https://portal.com/vagas?q=estagio"]})
    body = r.json()
    assert r.status_code == 200 and body["gemini_api_key"].startswith(MASK) and "secret" not in json.dumps(body)
    client.put("/api/settings", json={"gemini_api_key": body["gemini_api_key"]})  # máscara não sobrescreve
    assert db.get_settings().gemini_api_key == "AIza-secret-0000-1234"
    assert client.put("/api/settings", json={"search_urls": ["ftp://x"]}).status_code == 422
    client.put("/api/settings", json={"min_score": 65, "gemini_api_key": "", "search_urls": []})


def test_master_resume_validation(client):
    data = client.get("/api/master-resume").json()
    ok = client.post("/api/master-resume/validate", json=data).json()
    assert ok["valid"] and ok["experiences"] == 3
    broken = {**data, "experiences": [{**data["experiences"][0], "id": "com espaço"}]}
    r = client.post("/api/master-resume/validate", json=broken)
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"].startswith("experiences")


def _use_master_at(monkeypatch, target):
    monkeypatch.setattr("app.main.master_resume_path", lambda: target)
    monkeypatch.setattr("app.main.master_resume_exists", lambda: target.is_file())
    monkeypatch.setattr("app.llm_pipeline.master_resume_path", lambda: target)


def _personal(data):
    data["personal_info"]["name"] = "PESSOA REAL"
    data["personal_info"]["email"] = "pessoa@exemplo.org"
    return data


def test_master_resume_put_writes_backup(client, monkeypatch, tmp_path):
    target = tmp_path / "master_resume.json"
    _use_master_at(monkeypatch, target)
    data = _personal(client.get("/api/master-resume/example").json())
    first = client.put("/api/master-resume", json=data).json()
    assert first["saved"] and first["backup"] is None
    data["complementary_education"].append("Curso Teste")
    assert client.put("/api/master-resume", json=data).json()["backup"] == "master_resume.backup.json"
    assert "Curso Teste" in target.read_text(encoding="utf-8")
    assert (tmp_path / "master_resume.backup.json").is_file()


def test_onboarding_without_master_resume(client, monkeypatch, tmp_path):
    target = tmp_path / "nao_existe" / "master_resume.json"
    _use_master_at(monkeypatch, target)
    r = client.get("/api/master-resume")
    assert r.status_code == 404 and r.json()["detail"]["missing"] is True
    assert client.get("/api/health").json()["master_resume"]["exists"] is False
    example = client.get("/api/master-resume/example").json()
    assert example == json.loads(MASTER_RESUME_EXAMPLE_PATH.read_text(encoding="utf-8"))
    # não deixa salvar o modelo fictício como se fosse o currículo real
    r = client.put("/api/master-resume", json=example)
    assert r.status_code == 422 and not target.exists()
    # triagem sem currículo falha com mensagem clara
    text = "Estágio em análise de dados com Python, SQL e Power BI para o time de BI. " * 5
    job_id = client.post("/api/jobs/manual", json={"markdown": text}).json()["job"]["id"]
    r = client.post(f"/api/jobs/{job_id}/triage")
    assert r.status_code == 502 and "Currículo mestre não cadastrado" in r.json()["detail"]
    # depois de cadastrar, passa a existir
    assert client.put("/api/master-resume", json=_personal(example)).json()["saved"]
    assert client.get("/api/health").json()["master_resume"]["exists"] is True
    assert client.get("/api/master-resume").json()["personal_info"]["name"] == "PESSOA REAL"


def test_manual_job_archive_and_applications(client):
    text = "Vaga de estágio em desenvolvimento Python com FastAPI, SQL e Git. " * 6
    r = client.post("/api/jobs/manual", json={"markdown": text, "title": "Estágio API", "url": "https://x.com/vagas/9"})
    assert r.status_code == 201 and r.json()["created"]
    job_id = r.json()["job"]["id"]
    assert not client.post("/api/jobs/manual", json={"markdown": text}).json()["created"]  # dedup hash
    assert client.post(f"/api/jobs/{job_id}/archive").json()["archived"] is True
    assert all(j["id"] != job_id for j in client.get("/api/jobs").json())
    assert any(j["id"] == job_id for j in client.get("/api/jobs?archived=true").json())

    app_row = client.post("/api/applications", json={"job_id": job_id, "notes": "via site"}).json()
    upd = client.patch(f"/api/applications/{app_row['id']}", json={"status": "entrevista"}).json()
    assert upd["status"] == "entrevista" and upd["applied_at"]
    assert client.patch(f"/api/applications/{app_row['id']}", json={"status": "xx"}).status_code == 422
    assert client.get(f"/api/jobs/{job_id}/pdf").status_code == 404
    assert client.post("/api/settings/test/foo").status_code == 404


def test_scan_requires_input(client):
    db.init_db()
    for job in db.list_jobs(status="nova", archived=None):
        db.update_job(job["id"], status="descartada")
    r = client.post("/api/scan", json={"urls": [], "search_urls": [], "use_saved_search_urls": False})
    assert r.status_code == 400
    assert client.post("/api/scan", json={"urls": ["nota-url"]}).status_code == 422
