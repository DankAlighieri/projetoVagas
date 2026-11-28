import json

import pytest

from app.llm_pipeline import extract_json, verify_no_hallucinations, _post_process_match
from app.schemas import SkillGroup, TailoredExperience, TailoredProject
from tests.factories import faithful_tailored, ml_match, ml_posting


def _reasons(result):
    return {(i.value, i.reason) for i in result.issues}


def test_faithful_resume_passes(master):
    result = verify_no_hallucinations(faithful_tailored(master), master, ml_posting())
    assert result.passed, result.summary()
    assert result.checked_terms > 20


def test_real_metrics_are_allowed(master):
    t = faithful_tailored(master)
    t.projects[0].bullets = ["CNN com 97,8% de acurácia e redução de 85% no tamanho do modelo."]
    assert verify_no_hallucinations(t, master, ml_posting()).passed


@pytest.mark.parametrize(
    "bullet, value",
    [
        ("Deploy de modelos com Docker e Kubernetes.", "Docker"),
        ("Pipelines na AWS.", "AWS"),
        ("Aumento de 40% na precisão do classificador.", "40%"),
        ("Treinamento de modelos com PyTorch.", "PyTorch"),
        ("Projeto entregue para a Visionaria Tech.", "Visionaria Tech"),
    ],
)
def test_invented_terms_in_bullets_are_flagged(master, bullet, value):
    t = faithful_tailored(master)
    t.experiences[0].bullets.append(bullet)
    result = verify_no_hallucinations(t, master, ml_posting())
    assert not result.passed
    assert value in {i.value for i in result.issues}, result.summary()


def test_invented_skill_company_role_and_dates(master):
    t = faithful_tailored(master)
    t.skills.append(SkillGroup(category="DevOps", items=["Git", "Docker"]))
    t.experiences[0].role = "Engenheiro de Machine Learning Sênior"
    t.experiences[1].period = "2023 – Atual"
    t.experiences.append(TailoredExperience(id="exp_google", organization="Google", role="Estagiário", period="2025"))
    t.projects.append(TailoredProject(id="proj_fake", name="Projeto Inventado"))
    result = verify_no_hallucinations(t, master, ml_posting())
    values = {i.value for i in result.issues}
    assert {"Docker", "Engenheiro de Machine Learning Sênior", "2023 – Atual", "exp_google", "proj_fake"} <= values
    assert "Git" not in values


def test_normalization_tolerates_dash_and_case(master):
    t = faithful_tailored(master)
    t.experiences[0].period = t.experiences[0].period.replace("–", "-").upper()
    assert verify_no_hallucinations(t, master).passed


def test_summary_may_mention_target_company_but_not_unknown_tech(master):
    t = faithful_tailored(master, summary="Busco estágio na Visionaria Tech aplicando Python e TensorFlow.")
    assert verify_no_hallucinations(t, master, ml_posting()).passed
    t = faithful_tailored(master, summary="Experiência com Python e Flask.")
    assert ("Flask", "tecnologia ausente no currículo mestre") in _reasons(verify_no_hallucinations(t, master))


def test_post_process_match_drops_unknown_items(master):
    m = ml_match()
    m = m.model_copy(update={"matched_skills": ["python", "Docker"], "relevant_project_ids": ["proj_classificador", "x"]})
    out = _post_process_match(m, master, min_score=65)
    assert out.matched_skills == ["Python"] and out.relevant_project_ids == ["proj_classificador"]
    assert _post_process_match(ml_match(30), master, 65).recommendation == "descartar"


def test_extract_json_variants():
    payload = {"a": 1, "b": "x { y }"}
    assert extract_json(json.dumps(payload)) == payload
    assert extract_json("```json\n" + json.dumps(payload) + "\n```") == payload
    assert extract_json("Claro! Aqui está:\n" + json.dumps(payload) + "\nAbraço") == payload
