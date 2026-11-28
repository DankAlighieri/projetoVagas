"""Schemas Pydantic v2 do AutoResume & Job Matcher.

Agrupa três famílias de modelos:

* **Currículo Mestre** (``MasterResume``): valida ``data/master_resume.json``.
* **Pipeline de IA**: ``JobPosting`` (extração), ``MatchAnalysis`` (score),
  ``TailoredResume`` (reescrita) e ``AuditResult`` (guardrail anti-alucinação).
* **API / persistência**: ``LLMSettings``, ``ApplicationUpdate`` e afins.

Os modelos que o LLM preenche contêm apenas texto puro; o escape LaTeX é
responsabilidade exclusiva do ``renderer``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# --------------------------------------------------------------------------- #
# Tipos auxiliares
# --------------------------------------------------------------------------- #
JobStatus = Literal[
    "nova",  # coletada, aguardando triagem
    "triada",  # triagem concluída (score calculado)
    "aprovada",  # score >= corte, elegível para reescrita
    "descartada",  # score < corte
    "gerada",  # currículo sob medida gerado (PDF ou ao menos .tex)
    "bloqueada",  # guardrail anti-alucinação reprovou após todas as tentativas
    "erro",  # falha de coleta/triagem/geração
]

ApplicationStatus = Literal[
    "a_enviar",
    "enviada",
    "em_analise",
    "entrevista",
    "teste_tecnico",
    "oferta",
    "rejeitada",
    "desistencia",
]

APPLICATION_STATUSES: tuple[str, ...] = ApplicationStatus.__args__  # type: ignore[attr-defined]
JOB_STATUSES: tuple[str, ...] = JobStatus.__args__  # type: ignore[attr-defined]


def _strip_list(values: list[str]) -> list[str]:
    """Remove espaços, itens vazios e duplicatas preservando a ordem."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for value in values:
        item = " ".join(str(value).split())
        key = item.casefold()
        if item and key not in seen:
            seen.add(key)
            cleaned.append(item)
    return cleaned


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Lenient(BaseModel):
    """Para saídas de LLM: ignora chaves extras em vez de falhar."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


# --------------------------------------------------------------------------- #
# Currículo Mestre (fonte da verdade)
# --------------------------------------------------------------------------- #
class Language(_Strict):
    language: str = Field(min_length=1)
    proficiency: str = Field(min_length=1)


class PersonalInfo(_Strict):
    name: str = Field(min_length=1)
    location: str = ""
    phone: str = ""
    email: str = ""
    linkedin: str | None = None
    github: str | None = None
    languages: list[Language] = Field(default_factory=list)


class Education(_Strict):
    degree: str = Field(min_length=1)
    institution: str = Field(min_length=1)
    period: str = ""


class SkillsInventory(_Strict):
    languages: list[str] = Field(default_factory=list)
    frontend: list[str] = Field(default_factory=list)
    backend_and_apis: list[str] = Field(default_factory=list)
    ai_and_computer_vision: list[str] = Field(default_factory=list)
    embedded_and_electronics: list[str] = Field(default_factory=list)
    databases: list[str] = Field(default_factory=list)
    devops_and_tools: list[str] = Field(default_factory=list)
    software_engineering: list[str] = Field(default_factory=list)

    def all_skills(self) -> list[str]:
        skills: list[str] = []
        for values in self.model_dump().values():
            skills.extend(values)
        return _strip_list(skills)


SKILL_CATEGORY_LABELS: dict[str, str] = {
    "languages": "Linguagens",
    "frontend": "Front-end",
    "backend_and_apis": "Back-end e APIs",
    "ai_and_computer_vision": "IA e Visão Computacional",
    "embedded_and_electronics": "Embarcados e Eletrônica",
    "databases": "Bancos de Dados",
    "devops_and_tools": "DevOps e Ferramentas",
    "software_engineering": "Engenharia de Software",
}


class MasterExperience(_Strict):
    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_\-]+$")
    organization: str = Field(min_length=1)
    role: str = Field(min_length=1)
    period: str = ""
    domains: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)


class MasterProject(_Strict):
    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_\-]+$")
    name: str = Field(min_length=1)
    subtitle: str = ""
    period: str = ""
    repo: str | None = None
    domains: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)


class MasterResume(_Strict):
    personal_info: PersonalInfo
    education: list[Education] = Field(default_factory=list)
    complementary_education: list[str] = Field(default_factory=list)
    skills_inventory: SkillsInventory
    experiences: list[MasterExperience] = Field(default_factory=list)
    projects: list[MasterProject] = Field(default_factory=list)

    @field_validator("experiences", "projects")
    @classmethod
    def _unique_ids(cls, items: list[MasterExperience] | list[MasterProject]):
        ids = [item.id for item in items]
        duplicated = sorted({i for i in ids if ids.count(i) > 1})
        if duplicated:
            raise ValueError(f"ids duplicados: {', '.join(duplicated)}")
        return items

    def experience_by_id(self) -> dict[str, MasterExperience]:
        return {exp.id: exp for exp in self.experiences}

    def project_by_id(self) -> dict[str, MasterProject]:
        return {proj.id: proj for proj in self.projects}


# --------------------------------------------------------------------------- #
# Estágio A — Extração e Score
# --------------------------------------------------------------------------- #
class JobPosting(_Lenient):
    title: str = Field(min_length=1, description="Título da vaga")
    company: str | None = Field(default=None, description="Empresa contratante")
    location: str | None = None
    modality: Literal["remoto", "hibrido", "presencial", "nao_informado"] = "nao_informado"
    is_internship: bool = Field(default=True, description="Se é vaga de estágio")
    description_summary: str = Field(default="", description="Resumo objetivo da vaga (2-4 frases)")
    required_skills: list[str] = Field(default_factory=list)
    nice_to_have_skills: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    deadline: str | None = None
    url: str | None = None

    @field_validator("required_skills", "nice_to_have_skills", "responsibilities")
    @classmethod
    def _clean_lists(cls, values: list[str]) -> list[str]:
        return _strip_list(values)

    @field_validator("modality", mode="before")
    @classmethod
    def _normalize_modality(cls, value: object) -> str:
        text = str(value or "").casefold()
        if "remot" in text or "home" in text:
            return "remoto"
        if "hibr" in text or "híbr" in text or "hybrid" in text:
            return "hibrido"
        if "presen" in text or "on-site" in text or "onsite" in text:
            return "presencial"
        return "nao_informado"


class MatchAnalysis(_Lenient):
    score: int = Field(ge=0, le=100, description="Aderência 0-100")
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    relevant_experience_ids: list[str] = Field(default_factory=list)
    relevant_project_ids: list[str] = Field(default_factory=list)
    justification: str = ""
    recommendation: Literal["aplicar", "talvez", "descartar"] = "talvez"

    @field_validator("score", mode="before")
    @classmethod
    def _coerce_score(cls, value: object) -> int:
        if isinstance(value, str):
            value = value.replace("%", "").replace(",", ".").strip()
        number = round(float(value))  # type: ignore[arg-type]
        return max(0, min(100, number))

    @field_validator(
        "matched_skills", "missing_skills", "relevant_experience_ids", "relevant_project_ids"
    )
    @classmethod
    def _clean_lists(cls, values: list[str]) -> list[str]:
        return _strip_list(values)


class TriageResult(_Lenient):
    """Envelope retornado pelo LLM de triagem (uma única chamada)."""

    job: JobPosting
    match: MatchAnalysis


# --------------------------------------------------------------------------- #
# Estágio B — Reescrita Cirúrgica
# --------------------------------------------------------------------------- #
class SkillGroup(_Lenient):
    category: str = Field(min_length=1)
    items: list[str] = Field(default_factory=list)

    @field_validator("items")
    @classmethod
    def _clean_items(cls, values: list[str]) -> list[str]:
        return _strip_list(values)


class TailoredExperience(_Lenient):
    id: str = Field(min_length=1)
    organization: str = Field(min_length=1)
    role: str = Field(min_length=1)
    period: str = ""
    bullets: list[str] = Field(default_factory=list)


class TailoredProject(_Lenient):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    subtitle: str = ""
    period: str = ""
    repo: str | None = None
    bullets: list[str] = Field(default_factory=list)


class TailoredResume(_Lenient):
    summary: str = Field(default="", description="Resumo profissional de 2-3 frases")
    skills: list[SkillGroup] = Field(default_factory=list)
    experiences: list[TailoredExperience] = Field(default_factory=list)
    projects: list[TailoredProject] = Field(default_factory=list)
    diff_report: str = Field(default="", description="Markdown explicando o que mudou e por quê")


# --------------------------------------------------------------------------- #
# Guardrail anti-alucinação
# --------------------------------------------------------------------------- #
class AuditIssue(BaseModel):
    field: str
    value: str
    reason: str


class AuditResult(BaseModel):
    passed: bool
    issues: list[AuditIssue] = Field(default_factory=list)
    checked_terms: int = 0

    def summary(self) -> str:
        if self.passed:
            return f"Aprovado ({self.checked_terms} termos verificados)."
        lines = [f"- [{i.field}] '{i.value}': {i.reason}" for i in self.issues]
        return "Reprovado:\n" + "\n".join(lines)


# --------------------------------------------------------------------------- #
# Configurações e API
# --------------------------------------------------------------------------- #
MASK = "••••••••"


def mask_secret(value: str) -> str:
    if not value:
        return ""
    return f"{MASK}{value[-4:]}" if len(value) > 8 else MASK


class LLMSettings(_Strict):
    gemini_api_key: str = ""
    anthropic_api_key: str = ""
    ollama_api_base: str = "http://localhost:11434"
    triage_model: str = "gemini/gemini-2.5-flash"
    fallback_model: str = "ollama/qwen2.5:7b"
    rewrite_model: str = "anthropic/claude-sonnet-5-5"
    triage_rate_limit_seconds: float = Field(default=4.0, ge=0, le=120)
    min_score: int = Field(default=65, ge=0, le=100)
    max_hallucination_retries: int = Field(default=2, ge=0, le=5)
    search_urls: list[str] = Field(default_factory=list)

    def masked(self) -> dict:
        data = self.model_dump()
        for key in ("gemini_api_key", "anthropic_api_key"):
            data[key] = mask_secret(data[key])
        return data


class LLMSettingsUpdate(BaseModel):
    """Atualização parcial; chaves mascaradas (contendo ``MASK``) são ignoradas."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    gemini_api_key: str | None = None
    anthropic_api_key: str | None = None
    ollama_api_base: str | None = None
    triage_model: str | None = None
    fallback_model: str | None = None
    rewrite_model: str | None = None
    triage_rate_limit_seconds: float | None = Field(default=None, ge=0, le=120)
    min_score: int | None = Field(default=None, ge=0, le=100)
    max_hallucination_retries: int | None = Field(default=None, ge=0, le=5)
    search_urls: list[str] | None = None


class ApplicationUpdate(_Strict):
    status: ApplicationStatus | None = None
    notes: str | None = Field(default=None, max_length=20000)


class ApplicationCreate(_Strict):
    job_id: int
    notes: str = ""


class ScanRequest(_Strict):
    urls: list[str] = Field(default_factory=list, description="URLs diretas de vagas")
    search_urls: list[str] = Field(default_factory=list, description="URLs de páginas de busca")
    use_saved_search_urls: bool = False
    run_triage: bool = True
    max_links_per_search: int = Field(default=15, ge=1, le=100)

    @field_validator("urls", "search_urls")
    @classmethod
    def _valid_urls(cls, values: list[str]) -> list[str]:
        cleaned = _strip_list(values)
        for url in cleaned:
            if not url.lower().startswith(("http://", "https://")):
                raise ValueError(f"URL inválida (use http/https): {url}")
        return cleaned
