"""Teste de ponta a ponta (Tarefa 6.1) com LLMs simulados.

Fluxo real exercitado: servidor HTTP local com 2 vagas -> coleta (Crawl4AI ou
fallback httpx) -> Markdown + hash no SQLite -> triagem (Gemini simulado
falhando -> fallback Ollama simulado) -> 1 vaga aprovada (>=65%) e 1 descartada
(<65%) -> reescrita com alucinação na 1ª tentativa -> guardrail bloqueia e faz
retry -> 2ª tentativa fiel -> .tex/.pdf + diff_report.md via API.
"""

from __future__ import annotations

import http.server
import threading
import time

import litellm
import pytest
from fastapi.testclient import TestClient

from app import database as db
from app import renderer
from app.main import app
from tests.factories import faithful_tailored
from tests.fake_llm import FakeLLM, triage_payload

PAGES = {
    "/vagas/101/estagio-ml": """<html><head><title>Estágio em Machine Learning | Visionaria</title></head><body>
        <h1>Estágio em Machine Learning e Visão Computacional</h1>
        <p>A Visionaria busca estagiário(a) para treinar modelos de classificação de imagens.</p>
        <h2>Requisitos</h2><ul><li>Python</li><li>TensorFlow</li><li>Visão Computacional</li><li>Docker</li></ul>
        <h2>Responsabilidades</h2><ul><li>Construir datasets e rotular imagens</li><li>Treinar e avaliar modelos</li></ul>
        <p>Bolsa compatível com o mercado. Modalidade remota. Inscrições até 30/12.</p></body></html>""",
    "/vagas/202/estagio-contabil": """<html><head><title>Estágio em Contabilidade | Contábil SA</title></head><body>
        <h1>Estágio em Contabilidade</h1>
        <p>Contábil SA procura estudante de Ciências Contábeis para conciliação bancária e lançamentos fiscais.</p>
        <h2>Requisitos</h2><ul><li>Excel avançado</li><li>SAP</li><li>Cursando Ciências Contábeis</li></ul>
        <p>Atividades de apuração de impostos, notas fiscais e relatórios gerenciais. Presencial em São Paulo.</p>
        </body></html>""",
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = PAGES.get(self.path.rstrip("/"))
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture()
def job_site():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _triage_for(markdown: str) -> dict:
    if "Machine Learning" in markdown:
        return triage_payload("Estágio em Machine Learning", "Visionaria", 84,
                              ["Python", "TensorFlow", "Visão Computacional", "Docker"])
    return triage_payload("Estágio em Contabilidade", "Contábil SA", 12, ["Excel", "SAP"])


def test_end_to_end_flow(job_site, master, monkeypatch):
    db.init_db()
    hallucinated = faithful_tailored(master).model_dump()
    hallucinated["experiences"][0]["bullets"].append("Deploy dos modelos em produção com Docker na AWS, reduzindo custos em 35%.")
    hallucinated["skills"].append({"category": "DevOps", "items": ["Docker"]})
    faithful = faithful_tailored(master).model_dump()

    fake = FakeLLM(_triage_for, rewrites=[hallucinated, faithful], fail_providers={"gemini"})
    monkeypatch.setattr(litellm, "completion", fake)
    monkeypatch.setattr("app.llm_pipeline._gemini_limiter.wait", lambda *_: None)
    monkeypatch.setattr("app.llm_pipeline._ensure_ollama_reachable", lambda *_: None)

    with TestClient(app) as client:
        client.put("/api/settings", json={"gemini_api_key": "fake-key-para-teste", "anthropic_api_key": "fake", "min_score": 65,
                                          "max_hallucination_retries": 2})
        urls = [f"{job_site}/vagas/101/estagio-ml", f"{job_site}/vagas/202/estagio-contabil"]
        assert client.post("/api/scan", json={"urls": urls, "run_triage": True}).status_code == 202

        deadline = time.time() + 180
        status = client.get("/api/scan/status").json()
        while status["running"] and time.time() < deadline:
            time.sleep(0.5)
            status = client.get("/api/scan/status").json()
        log = "\n".join(status["log"])
        assert status["phase"] == "concluido", log
        assert status["created"] == 2 and status["triaged"] == 2 and status["approved"] == 1, log

        jobs = {j["title"]: j for j in client.get("/api/jobs").json()}
        ml, cont = jobs["Estágio em Machine Learning"], jobs["Estágio em Contabilidade"]
        assert ml["score"] == 84 and ml["status"] == "aprovada"
        assert cont["score"] == 12 and cont["status"] == "descartada"
        assert ml["triage_model"] == "ollama/qwen2.5:7b" and "Fallback" in (ml["error"] or "")
        # matched_skills pós-processado contém apenas itens do inventário
        assert set(ml["match"]["matched_skills"]) <= set(master.skills_inventory.all_skills())

        detail = client.get(f"/api/jobs/{ml['id']}").json()
        assert "<" not in detail["markdown"] and "TensorFlow" in detail["markdown"]  # Markdown limpo

        # Vaga descartada não gera sem force
        assert client.post(f"/api/jobs/{cont['id']}/generate").status_code == 400

        result = client.post(f"/api/jobs/{ml['id']}/generate").json()
        assert result["status"] == "gerada" and result["attempts"] == 2
        first, second = result["audit_history"]
        assert not first["passed"] and second["passed"]
        flagged = {i["value"] for i in first["issues"]}
        assert {"Docker", "AWS", "35%"} <= flagged

        # O feedback do guardrail foi enviado na 2ª chamada ao Claude
        claude_calls = [c for c in fake.calls if c["model"].startswith("anthropic/")]
        assert len(claude_calls) == 2 and "REPROVADA PELO AUDITOR" in claude_calls[1]["messages"][-1]["content"]

        diff = client.get(f"/api/jobs/{ml['id']}/diff")
        assert diff.status_code == 200 and "Tentativa 1: reprovada" in diff.text and "Tentativa 2: aprovada" in diff.text
        assert client.get(f"/api/jobs/{ml['id']}/tex").status_code == 200
        pdf = client.get(f"/api/jobs/{ml['id']}/pdf")
        if renderer.find_pdflatex():
            assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        else:
            assert pdf.status_code == 404  # sem pdflatex: só .tex, erro explicado na vaga
            assert "pdflatex" in client.get(f"/api/jobs/{ml['id']}").json()["error"]

        apps = client.get("/api/applications").json()
        assert ml["id"] in [a["job_id"] for a in apps]


def test_guardrail_blocks_pdf_after_retries(master, monkeypatch):
    db.init_db()
    bad = faithful_tailored(master).model_dump()
    bad["summary"] = "Experiência sólida com Kubernetes e Terraform."
    fake = FakeLLM(_triage_for, rewrites=[bad, bad, bad])
    monkeypatch.setattr(litellm, "completion", fake)
    monkeypatch.setattr("app.llm_pipeline._gemini_limiter.wait", lambda *_: None)
    monkeypatch.setattr("app.llm_pipeline._ensure_ollama_reachable", lambda *_: None)

    with TestClient(app) as client:
        client.put("/api/settings", json={"gemini_api_key": "fake", "anthropic_api_key": "fake",
                                          "max_hallucination_retries": 2})
        text = "Estágio em Machine Learning com Python, TensorFlow e Visão Computacional. " * 5
        job_id = client.post("/api/jobs/manual", json={"markdown": text}).json()["job"]["id"]
        assert client.post(f"/api/jobs/{job_id}/triage").json()["status"] == "aprovada"
        result = client.post(f"/api/jobs/{job_id}/generate").json()
        assert result["status"] == "bloqueada" and result["attempts"] == 3 and result["pdf_path"] is None
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "bloqueada" and job["application"]["tex_path"] is None
        assert client.get(f"/api/jobs/{job_id}/pdf").status_code == 404
