"""Construtores de dados de teste a partir do currículo mestre real."""

from __future__ import annotations

from app.schemas import (
    JobPosting,
    MasterResume,
    MatchAnalysis,
    SkillGroup,
    TailoredExperience,
    TailoredProject,
    TailoredResume,
)


def faithful_tailored(master: MasterResume, **overrides) -> TailoredResume:
    """TailoredResume 100% fiel ao mestre (deve passar no guardrail)."""
    inv = master.skills_inventory
    data = dict(
        summary=(
            "Estudante de Engenharia de Computação na UNIVASF com experiência em Python, "
            "Machine Learning e sistemas embarcados com ESP32."
        ),
        skills=[
            SkillGroup(category="Linguagens", items=inv.languages[:4]),
            SkillGroup(category="IA e Visão Computacional", items=inv.ai_and_computer_vision[:5]),
        ],
        experiences=[
            TailoredExperience(
                id=e.id, organization=e.organization, role=e.role, period=e.period, bullets=e.bullets[:2]
            )
            for e in master.experiences
        ],
        projects=[
            TailoredProject(
                id=p.id, name=p.name, subtitle=p.subtitle, period=p.period, repo=p.repo, bullets=p.bullets
            )
            for p in master.projects[:3]
        ],
        diff_report="## Ajustes realizados\n- Reordenação por relevância.",
    )
    data.update(overrides)
    return TailoredResume(**data)


def ml_posting(**overrides) -> JobPosting:
    data = dict(
        title="Estágio em Machine Learning",
        company="Visionaria Tech",
        location="Recife, PE",
        modality="hibrido",
        is_internship=True,
        description_summary="Estágio em visão computacional.",
        required_skills=["Python", "TensorFlow", "Visão Computacional", "Docker"],
        nice_to_have_skills=["PyTorch", "AWS"],
        responsibilities=["Treinar modelos"],
        url="https://example.com/vagas/1",
    )
    data.update(overrides)
    return JobPosting(**data)


def ml_match(score: int = 82) -> MatchAnalysis:
    return MatchAnalysis(
        score=score,
        matched_skills=["Python", "TensorFlow", "Visão Computacional"],
        missing_skills=["Docker", "PyTorch", "AWS"],
        relevant_experience_ids=["exp_neurotriagem"],
        relevant_project_ids=["proj_mnist"],
        justification="Forte aderência em IA.",
        recommendation="aplicar",
    )
