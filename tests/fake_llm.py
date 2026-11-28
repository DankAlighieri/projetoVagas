"""Substituto determinístico de ``litellm.completion`` para testes (sem rede, sem custo)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Callable


def _response(content: str, finish_reason: str = "stop") -> SimpleNamespace:
    message = SimpleNamespace(content=content)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish_reason)])


class FakeLLM:
    """Roteia respostas por provedor e registra cada chamada.

    ``triage``: função (markdown_da_vaga) -> dict TriageResult
    ``rewrites``: lista de dicts TailoredResume devolvidos em sequência
    ``fail_providers``: provedores que levantam erro (para testar fallback)
    """

    def __init__(
        self,
        triage: Callable[[str], dict[str, Any]],
        rewrites: list[dict[str, Any]] | None = None,
        fail_providers: set[str] | None = None,
    ) -> None:
        self.triage = triage
        self.rewrites = list(rewrites or [])
        self.fail_providers = fail_providers or set()
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> SimpleNamespace:
        model = kwargs["model"]
        provider = model.split("/", 1)[0]
        self.calls.append(kwargs)
        if provider in self.fail_providers:
            raise RuntimeError(f"RateLimitError simulado para {provider}")
        user = kwargs["messages"][-1]["content"]
        if provider == "anthropic":
            assert "temperature" not in kwargs, "Claude Sonnet 5.5 não aceita temperature"
            if not self.rewrites:
                raise AssertionError("Sem respostas de reescrita restantes no FakeLLM")
            return _response(json.dumps(self.rewrites.pop(0), ensure_ascii=False))
        job_markdown = user.split("## VAGA (Markdown)", 1)[-1]
        return _response("```json\n" + json.dumps(self.triage(job_markdown), ensure_ascii=False) + "\n```")


def triage_payload(title: str, company: str, score: int, required: list[str]) -> dict[str, Any]:
    return {
        "job": {
            "title": title, "company": company, "location": "Remoto", "modality": "Remoto",
            "is_internship": True, "description_summary": f"Estágio: {title}.",
            "required_skills": required, "nice_to_have_skills": [], "responsibilities": [],
            "deadline": None,
        },
        "match": {
            "score": score, "matched_skills": [s for s in required if s in {"Python", "TensorFlow", "C", "ESP32"}],
            "missing_skills": [s for s in required if s not in {"Python", "TensorFlow", "C", "ESP32"}],
            "relevant_experience_ids": ["exp_laboratorio"], "relevant_project_ids": ["proj_classificador"],
            "justification": "Avaliação simulada.", "recommendation": "aplicar" if score >= 65 else "descartar",
        },
    }
