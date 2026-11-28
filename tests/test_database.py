from app import database as db
from app.schemas import LLMSettingsUpdate, MASK


def test_settings_seed_and_mask_preserved(db_path):
    s = db.get_settings(db_path)
    assert s.min_score == 65
    db.update_settings(LLMSettingsUpdate(gemini_api_key="real-key-123456", min_score=70), db_path)
    db.update_settings(LLMSettingsUpdate(gemini_api_key=MASK + "3456"), db_path)
    s = db.get_settings(db_path)
    assert s.gemini_api_key == "real-key-123456"
    assert s.min_score == 70


def test_job_dedup_and_update(db_path):
    job_id, created = db.insert_job(content_hash="abc", markdown="# Vaga", url="https://x/1", db_path=db_path)
    again, created2 = db.insert_job(content_hash="abc", markdown="# Vaga", db_path=db_path)
    assert created and not created2 and job_id == again
    db.update_job(job_id, title="Estágio", score=80, status="aprovada", match={"score": 80}, db_path=db_path)
    job = db.get_job(job_id, db_path)
    assert job["match"] == {"score": 80} and job["status"] == "aprovada"
    assert [j["id"] for j in db.list_jobs(min_score=70, db_path=db_path)] == [job_id]
    assert db.list_jobs(search="Estág", db_path=db_path)
    db.update_job(job_id, archived=True, db_path=db_path)
    assert db.list_jobs(db_path=db_path) == []
    assert db.job_stats(db_path)["archived"] == 1


def test_application_lifecycle(db_path):
    job_id, _ = db.insert_job(content_hash="h", markdown="m", db_path=db_path)
    app = db.upsert_application(job_id, pdf_path="outputs/x.pdf", tailored={"summary": "s"}, db_path=db_path)
    assert app["status"] == "a_enviar" and app["tailored"] == {"summary": "s"}
    upd = db.update_application(app["id"], status="enviada", notes="enviado via site", db_path=db_path)
    assert upd["applied_at"] and upd["notes"] == "enviado via site"
    assert db.list_applications(db_path=db_path)[0]["title"] is None
    db.delete_job(job_id, db_path)
    assert db.get_application(app["id"], db_path) is None  # cascade
