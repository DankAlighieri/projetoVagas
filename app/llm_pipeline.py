"""Pipeline de IA híbrido (litellm) + guardrail determinístico anti-alucinação.

Estágio A — Triagem custo zero
    ``gemini/gemini-2.5-flash`` (Google AI Studio Free Tier, com rate limit) e
    fallback automático para ``ollama/qwen2.5:7b`` local quando falta a chave,
    a cota estoura ou a API falha. Uma única chamada extrai ``JobPosting`` e
    calcula ``MatchAnalysis``.

Estágio B — Reescrita cirúrgica
    ``anthropic/claude-sonnet-5-5`` só para vagas com score >= corte. Gera
    ``TailoredResume`` + ``diff_report`` a partir EXCLUSIVAMENTE do currículo
    mestre.

Guardrail
    ``verify_no_hallucinations`` cruza skills, empresas, cargos, datas,
    métricas e tecnologias citadas com ``data/master_resume.json``. Se reprovar,
    o PDF é bloqueado e a reescrita é refeita (até ``max_hallucination_retries``)
    com o relatório de problemas como feedback.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app import database as db
from app.config import master_resume_path
from app.schemas import (
    SKILL_CATEGORY_LABELS,
    AuditIssue,
    AuditResult,
    JobPosting,
    LLMSettings,
    MasterResume,
    MatchAnalysis,
    TailoredResume,
    TriageResult,
)

logger = logging.getLogger(__name__)

TRIAGE_MAX_TOKENS = 4_000
REWRITE_MAX_TOKENS = 16_000
REQUEST_TIMEOUT = 180


class LLMError(RuntimeError):
    """Falha irrecuperável ao obter resposta válida de um LLM."""


# --------------------------------------------------------------------------- #
# Currículo mestre
# --------------------------------------------------------------------------- #
class MasterResumeMissingError(LLMError):
    """A pessoa ainda não cadastrou o próprio currículo mestre."""


def load_master_resume() -> MasterResume:
    path = master_resume_path()
    if not path.is_file():
        raise MasterResumeMissingError(
            "Currículo mestre não cadastrado. Abra a aba 'Currículo mestre', preencha seus dados "
            "(você pode partir do modelo de exemplo) e salve antes de triar ou gerar currículos."
        )
    try:
        return MasterResume.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as exc:
        raise LLMError(f"Currículo mestre inválido ({path.name}): {exc.error_count()} erro(s). Corrija na aba 'Currículo mestre'.") from exc


def _compact_master_for_triage(master: MasterResume) -> dict[str, Any]:
    return {
        "skills_inventory": master.skills_inventory.model_dump(),
        "experiences": [
            {"id": e.id, "organization": e.organization, "role": e.role, "period": e.period,
             "domains": e.domains, "bullets": e.bullets}
            for e in master.experiences
        ],
        "projects": [
            {"id": p.id, "name": p.name, "subtitle": p.subtitle, "domains": p.domains, "bullets": p.bullets}
            for p in master.projects
        ],
        "education": [e.model_dump() for e in master.education],
        "complementary_education": master.complementary_education,
    }


# --------------------------------------------------------------------------- #
# Infra de chamadas (litellm)
# --------------------------------------------------------------------------- #
class _RateLimiter:
    """Garante intervalo mínimo entre chamadas (thread-safe)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self, min_interval: float) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last
            if elapsed < min_interval:
                time.sleep(min_interval - elapsed)
            self._last = time.monotonic()


_gemini_limiter = _RateLimiter()


def _provider(model: str) -> str:
    return model.split("/", 1)[0].lower() if "/" in model else "openai"


def _ensure_ollama_reachable(api_base: str) -> None:
    """Falha rápido (3s) se o Ollama não estiver rodando, em vez dos ~30s do litellm."""
    import httpx

    try:
        httpx.get(f"{api_base.rstrip('/')}/api/tags", timeout=3).raise_for_status()
    except httpx.HTTPError as exc:
        raise LLMError(
            f"Ollama indisponível em {api_base} ({exc.__class__.__name__}). "
            "Inicie com 'ollama serve' e baixe o modelo com 'ollama pull qwen2.5:7b'."
        ) from exc


def _call_llm(
    model: str,
    messages: list[dict[str, str]],
    settings: LLMSettings,
    *,
    max_tokens: int,
    json_mode: bool = True,
) -> str:
    import litellm

    litellm.suppress_debug_info = True
    provider = _provider(model)
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "timeout": REQUEST_TIMEOUT,
        "drop_params": True,
        "num_retries": 1,
    }
    if provider == "gemini":
        if not settings.gemini_api_key:
            raise LLMError("Chave do Gemini (Google AI Studio) não configurada.")
        kwargs["api_key"] = settings.gemini_api_key
        kwargs["temperature"] = 0.1
        _gemini_limiter.wait(settings.triage_rate_limit_seconds)
    elif provider == "ollama":
        _ensure_ollama_reachable(settings.ollama_api_base)
        kwargs["api_base"] = settings.ollama_api_base
        kwargs["temperature"] = 0.1
    elif provider == "anthropic":
        if not settings.anthropic_api_key:
            raise LLMError("Chave da Anthropic não configurada.")
        kwargs["api_key"] = settings.anthropic_api_key
        # Claude Sonnet 5.5 rejeita temperature/top_p não-padrão: não enviar.
    if json_mode and provider in {"gemini", "ollama"}:
        kwargs["response_format"] = {"type": "json_object"}

    response = litellm.completion(**kwargs)
    choice = response.choices[0]
    finish = getattr(choice, "finish_reason", None)
    content = (choice.message.content or "").strip()
    if finish == "refusal":
        raise LLMError(f"O modelo {model} recusou a solicitação.")
    if finish == "length" and not content.rstrip().endswith("}"):
        raise LLMError(f"Resposta de {model} truncada (max_tokens={max_tokens}).")
    if not content:
        raise LLMError(f"Resposta vazia de {model} (finish_reason={finish}).")
    return content


def extract_json(text: str) -> dict[str, Any]:
    """Extrai o primeiro objeto JSON balanceado de uma resposta (tolera cercas ```)."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    try:
        value = json.loads(cleaned)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    while start != -1:
        depth, in_string, escape = 0, False, False
        for index in range(start, len(cleaned)):
            char = cleaned[index]
            if in_string:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    try:
                        value = json.loads(cleaned[start : index + 1])
                        if isinstance(value, dict):
                            return value
                    except json.JSONDecodeError:
                        break
        start = cleaned.find("{", start + 1)
    raise LLMError("Não foi possível extrair JSON válido da resposta do modelo.")


def _call_structured(model, messages, settings, schema_cls, *, max_tokens):
    """Chama o LLM e valida com Pydantic; uma tentativa de reparo em caso de erro."""
    raw = _call_llm(model, messages, settings, max_tokens=max_tokens)
    try:
        return schema_cls.model_validate(extract_json(raw))
    except (LLMError, ValidationError) as exc:
        logger.info("Resposta inválida de %s, tentando reparo: %s", model, exc)
        repair = messages + [
            {"role": "assistant", "content": raw[:12_000]},
            {"role": "user", "content": (
                "A resposta anterior não é um JSON válido para o schema exigido. Erro:\n"
                f"{str(exc)[:2000]}\n\nResponda novamente APENAS com o JSON corrigido."
            )},
        ]
        raw = _call_llm(model, repair, settings, max_tokens=max_tokens)
        try:
            return schema_cls.model_validate(extract_json(raw))
        except ValidationError as exc2:
            raise LLMError(f"JSON inválido de {model} após reparo: {exc2}") from exc2


# --------------------------------------------------------------------------- #
# Estágio A — Triagem
# --------------------------------------------------------------------------- #
TRIAGE_SYSTEM = """Você é um recrutador técnico rigoroso que avalia vagas de ESTÁGIO para um candidato.
Tarefas:
1. Extraia os dados da vaga do Markdown fornecido.
2. Compare a vaga com o perfil do candidato e atribua um score de aderência de 0 a 100.

Critérios do score: 50% hard skills obrigatórias atendidas, 20% experiências/projetos no mesmo domínio,
15% diferenciais atendidos, 15% compatibilidade de nível (estágio) e formação.
Penalize fortemente se a vaga não for de estágio ou exigir formação já concluída.

Regras:
- "matched_skills" só pode conter skills que EXISTEM no perfil do candidato.
- "missing_skills" lista exigências da vaga ausentes no perfil.
- "relevant_experience_ids"/"relevant_project_ids" usam exatamente os ids do perfil.
- "recommendation": "aplicar" (>=65), "talvez" (45-64) ou "descartar" (<45).
- Não invente informações da vaga: use null/listas vazias quando não houver dado.

Responda APENAS com JSON neste formato:
{"job": {"title": str, "company": str|null, "location": str|null,
         "modality": "remoto"|"hibrido"|"presencial"|"nao_informado", "is_internship": bool,
         "description_summary": str, "required_skills": [str], "nice_to_have_skills": [str],
         "responsibilities": [str], "deadline": str|null},
 "match": {"score": int, "matched_skills": [str], "missing_skills": [str],
           "relevant_experience_ids": [str], "relevant_project_ids": [str],
           "justification": str, "recommendation": "aplicar"|"talvez"|"descartar"}}"""


def _triage_messages(markdown: str, master: MasterResume) -> list[dict[str, str]]:
    profile = json.dumps(_compact_master_for_triage(master), ensure_ascii=False)
    return [
        {"role": "system", "content": TRIAGE_SYSTEM},
        {"role": "user", "content": f"## PERFIL DO CANDIDATO (JSON)\n{profile}\n\n## VAGA (Markdown)\n{markdown}"},
    ]


def _post_process_match(match: MatchAnalysis, master: MasterResume, min_score: int) -> MatchAnalysis:
    """Remove do resultado itens que não existem no perfil (anti-alucinação na triagem)."""
    inventory = {_norm(s): s for s in master.skills_inventory.all_skills()}
    matched = [inventory[_norm(s)] for s in match.matched_skills if _norm(s) in inventory]
    exp_ids = set(master.experience_by_id())
    proj_ids = set(master.project_by_id())
    if match.score >= min_score:
        recommendation = "aplicar"
    elif match.score >= max(0, min_score - 20):
        recommendation = "talvez"
    else:
        recommendation = "descartar"
    return match.model_copy(update={
        "matched_skills": matched,
        "relevant_experience_ids": [i for i in match.relevant_experience_ids if i in exp_ids],
        "relevant_project_ids": [i for i in match.relevant_project_ids if i in proj_ids],
        "recommendation": recommendation,
    })


@dataclass
class TriageOutcome:
    result: TriageResult
    model_used: str
    fallback_reason: str | None = None


def triage_job(
    markdown: str, settings: LLMSettings, master: MasterResume | None = None, url: str | None = None
) -> TriageOutcome:
    """Executa o Estágio A com fallback automático Gemini -> Ollama."""
    master = master or load_master_resume()
    messages = _triage_messages(markdown, master)
    fallback_reason: str | None = None
    result: TriageResult | None = None
    model_used = settings.triage_model

    primary_is_gemini = _provider(settings.triage_model) == "gemini"
    if primary_is_gemini and not settings.gemini_api_key:
        fallback_reason = "Chave do Gemini ausente"
    else:
        try:
            result = _call_structured(
                settings.triage_model, messages, settings, TriageResult, max_tokens=TRIAGE_MAX_TOKENS
            )
        except Exception as exc:  # cota, rede, autenticação, JSON inválido...
            fallback_reason = f"{exc.__class__.__name__}: {str(exc)[:300]}"
            logger.warning("Triagem com %s falhou; usando fallback: %s", settings.triage_model, exc)

    if result is None:
        model_used = settings.fallback_model
        try:
            result = _call_structured(
                settings.fallback_model, messages, settings, TriageResult, max_tokens=TRIAGE_MAX_TOKENS
            )
        except Exception as exc:
            raise LLMError(
                f"Triagem falhou no modelo principal ({fallback_reason}) e no fallback "
                f"{settings.fallback_model} ({exc.__class__.__name__}: {str(exc)[:300]}). "
                "Verifique a chave do Gemini ou se o Ollama está rodando (ollama serve / ollama pull qwen2.5:7b)."
            ) from exc

    job = result.job.model_copy(update={"url": url or result.job.url})
    match = _post_process_match(result.match, master, settings.min_score)
    return TriageOutcome(TriageResult(job=job, match=match), model_used, fallback_reason)


def triage_and_store(job_id: int, settings: LLMSettings | None = None, *, db_path=None) -> dict:
    """Roda a triagem de uma vaga do banco e persiste extração, score e status."""
    settings = settings or db.get_settings(db_path)
    job = db.get_job(job_id, db_path)
    if job is None:
        raise LLMError(f"Vaga #{job_id} não encontrada.")
    try:
        outcome = triage_job(job["markdown"], settings, url=job.get("url"))
    except LLMError as exc:
        return db.update_job(job_id, status="erro", error=str(exc), db_path=db_path)  # type: ignore[return-value]
    posting, match = outcome.result.job, outcome.result.match
    status = "aprovada" if match.score >= settings.min_score else "descartada"
    note = f"Fallback: {outcome.fallback_reason}" if outcome.fallback_reason else None
    return db.update_job(  # type: ignore[return-value]
        job_id,
        title=posting.title,
        company=posting.company,
        location=posting.location,
        posting=posting,
        match=match,
        score=match.score,
        status=status,
        error=note,
        triage_model=outcome.model_used,
        db_path=db_path,
    )


# --------------------------------------------------------------------------- #
# Estágio B — Reescrita cirúrgica
# --------------------------------------------------------------------------- #
REWRITE_SYSTEM = """Você é um especialista em currículos técnicos que adapta currículos para vagas de estágio
SEM JAMAIS INVENTAR INFORMAÇÕES. O "CURRÍCULO MESTRE" é a única fonte da verdade.

REGRAS INVIOLÁVEIS
1. Não crie tecnologias, ferramentas, empresas, cargos, datas, métricas, números ou resultados que não estejam
   literalmente no currículo mestre. Se a vaga pede algo que o candidato não tem, NÃO mencione: registre em
   "Lacunas" no diff_report.
2. Em "experiences" e "projects", copie EXATAMENTE (caractere por caractere) os campos id, organization,
   role, period (e name, subtitle, repo nos projetos) do currículo mestre.
3. Bullets: você pode reescrever, reordenar, condensar e enfatizar palavras-chave da vaga, mas cada bullet
   deve ser uma reformulação fiel de bullets existentes daquele mesmo item. Nada de fatos novos.
   Não cite o nome da empresa da vaga nos bullets.
4. "skills": agrupe apenas itens que existem em skills_inventory (grafia idêntica), priorizando os
   relevantes para a vaga. Categorias sugeridas: {categories}.
5. Inclua TODAS as experiências (ordene por relevância) e os 3 a 5 projetos mais relevantes.
6. "summary": 2 a 3 frases, em português, só com fatos do currículo mestre.
7. Texto puro: sem Markdown, sem LaTeX, sem emojis nos campos do currículo.

"diff_report" (Markdown) deve conter as seções:
## Ajustes realizados (o que mudou e por quê)
## Palavras-chave da vaga atendidas
## Lacunas (exigências da vaga ausentes no currículo mestre — não incluídas)

Responda APENAS com JSON:
{{"summary": str,
  "skills": [{{"category": str, "items": [str]}}],
  "experiences": [{{"id": str, "organization": str, "role": str, "period": str, "bullets": [str]}}],
  "projects": [{{"id": str, "name": str, "subtitle": str, "period": str, "repo": str|null, "bullets": [str]}}],
  "diff_report": str}}"""


def _rewrite_messages(
    master: MasterResume, posting: JobPosting, match: MatchAnalysis, feedback: AuditResult | None
) -> list[dict[str, str]]:
    system = REWRITE_SYSTEM.format(categories=", ".join(SKILL_CATEGORY_LABELS.values()))
    user = (
        f"## CURRÍCULO MESTRE (JSON)\n{master.model_dump_json(indent=1)}\n\n"
        f"## VAGA (JSON)\n{posting.model_dump_json(indent=1)}\n\n"
        f"## ANÁLISE DE ADERÊNCIA (JSON)\n{match.model_dump_json(indent=1)}"
    )
    if feedback and not feedback.passed:
        user += (
            "\n\n## ATENÇÃO — A TENTATIVA ANTERIOR FOI REPROVADA PELO AUDITOR ANTI-ALUCINAÇÃO\n"
            f"{feedback.summary()}\n"
            "Corrija TODOS os itens acima removendo ou substituindo pelo texto exato do currículo mestre."
        )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def tailor_resume(
    master: MasterResume,
    posting: JobPosting,
    match: MatchAnalysis,
    settings: LLMSettings,
    feedback: AuditResult | None = None,
) -> TailoredResume:
    messages = _rewrite_messages(master, posting, match, feedback)
    return _call_structured(
        settings.rewrite_model, messages, settings, TailoredResume, max_tokens=REWRITE_MAX_TOKENS
    )


# --------------------------------------------------------------------------- #
# Guardrail determinístico anti-alucinação
# --------------------------------------------------------------------------- #
# Tecnologias comuns em vagas. Se aparecerem no texto gerado sem existirem no
# currículo mestre, são tratadas como invenção. (Termos curtos/ambíguos ficam
# na lista case-sensitive.)
TECH_TERMS: tuple[str, ...] = (
    "Docker", "Kubernetes", "AWS", "Azure", "GCP", "Google Cloud", "Terraform", "Ansible", "Jenkins",
    "GitLab", "GitHub Actions", "CI/CD", "Node.js", "NodeJS", "Express", "NestJS", "Django", "Flask",
    "FastAPI", "Ruby", "Rails", "PHP", "Laravel", "C#", ".NET", "ASP.NET", "Kotlin", "Rust", "Scala",
    "MATLAB", "Angular", "Vue", "Vue.js", "Svelte", "Redux", "GraphQL", "gRPC", "Kafka", "RabbitMQ",
    "Redis", "MongoDB", "Cassandra", "DynamoDB", "Elasticsearch", "Oracle", "SQL Server", "SQLite",
    "MariaDB", "Firebase", "Supabase", "Spark", "Hadoop", "Airflow", "Pandas", "PyTorch", "OpenCV",
    "YOLO", "Hugging Face", "LangChain", "OpenAI", "Power BI", "Tableau", "Excel", "Figma", "Jira",
    "Selenium", "Cypress", "Jest", "JUnit", "pytest", "Arduino", "Raspberry Pi", "STM32", "Zephyr",
    "MQTT", "Bluetooth", "Zigbee", "Modbus", "Ladder", "SolidWorks", "AutoCAD", "Altium", "Eagle",
    "VHDL", "Verilog", "FPGA", "Bash", "PowerShell", "Nginx", "Microsserviços", "Microservices",
    "Kanban", "Salesforce", "Unity", "Unreal", "Flutter", "React Native", "Android", "iOS",
    "Electron", "WebSocket", "HTML", "CSS", "Sass", "Bootstrap", "Material UI", "Prisma", "TypeORM",
    "Hibernate", "JPA", "Gradle", "Webpack", "Matplotlib", "Jupyter", "XGBoost", "LightGBM",
    "Keras Tuner", "MLflow", "Databricks", "Snowflake", "BigQuery", "Looker", "Grafana", "Prometheus",
    "Linux Embarcado", "Yocto", "Simulink", "LabVIEW", "Proteus", "Ethernet", "Wi-Fi",
)
CASE_SENSITIVE_TERMS: tuple[str, ...] = ("CAN", "PLC", "CLP", "BLE", "LLM", "GPT", "IoT", "UART", "SPI", "I2C", "ROS", "SAP")

_NUMBER_RE = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?\s?%?")


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _norm(text: str | None) -> str:
    """Normalização para comparação: sem acentos, minúsculas, traços e espaços unificados."""
    value = _strip_accents(str(text or "")).casefold()
    value = re.sub(r"[‐-―\-]+", "-", value)
    value = re.sub(r"\s*-\s*", " - ", value)
    return " ".join(value.split())


def _term_pattern(term: str, case_sensitive: bool = False) -> re.Pattern[str]:
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(rf"(?<![\w#+.]){re.escape(term)}(?![\w#+])", flags)


def _contains_term(haystack: str, term: str, case_sensitive: bool = False) -> bool:
    if case_sensitive:
        return bool(_term_pattern(term, True).search(haystack))
    return bool(_term_pattern(_strip_accents(term)).search(_strip_accents(haystack)))


def _master_corpus(master: MasterResume) -> str:
    parts: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            parts.append(value)

    walk(master.model_dump())
    return "\n".join(parts)


def _normalize_number(token: str) -> str:
    return token.replace(" ", "").replace(",", ".").rstrip("%")


@dataclass
class _Auditor:
    master: MasterResume
    posting: JobPosting | None = None
    issues: list[AuditIssue] = field(default_factory=list)
    checked: int = 0

    def __post_init__(self) -> None:
        self.corpus = _master_corpus(self.master)
        self.corpus_numbers = {_normalize_number(n) for n in _NUMBER_RE.findall(self.corpus)}
        self.inventory = {_norm(s) for s in self.master.skills_inventory.all_skills()}
        self.experiences = self.master.experience_by_id()
        self.projects = self.master.project_by_id()

    def flag(self, field_name: str, value: str, reason: str) -> None:
        issue = AuditIssue(field=field_name, value=value, reason=reason)
        if issue not in self.issues:
            self.issues.append(issue)

    def expect_equal(self, field_name: str, generated: str | None, expected: str | None) -> None:
        self.checked += 1
        if _norm(generated) != _norm(expected):
            self.flag(field_name, str(generated), f"difere do currículo mestre (esperado: '{expected}')")

    def check_text(self, field_name: str, text: str, forbid_target_company: bool = True) -> None:
        if not text:
            return
        for term in TECH_TERMS:
            if _contains_term(text, term):
                self.checked += 1
                if not _contains_term(self.corpus, term):
                    self.flag(field_name, term, "tecnologia ausente no currículo mestre")
        for term in CASE_SENSITIVE_TERMS:
            if _contains_term(text, term, case_sensitive=True):
                self.checked += 1
                if not _contains_term(self.corpus, term, case_sensitive=True):
                    self.flag(field_name, term, "termo técnico ausente no currículo mestre")
        for token in _NUMBER_RE.findall(text):
            number = _normalize_number(token)
            self.checked += 1
            if number not in self.corpus_numbers:
                self.flag(field_name, token.strip(), "número/métrica/data ausente no currículo mestre")
        if self.posting:
            for skill in [*self.posting.required_skills, *self.posting.nice_to_have_skills]:
                if len(skill) < 2 or _contains_term(self.corpus, skill):
                    continue
                self.checked += 1
                if _contains_term(text, skill):
                    self.flag(field_name, skill, "exigência da vaga que o candidato não possui")
            company = (self.posting.company or "").strip()
            if forbid_target_company and len(company) >= 3 and not _contains_term(self.corpus, company):
                self.checked += 1
                if _contains_term(text, company):
                    self.flag(field_name, company, "cita a empresa da vaga como se fosse experiência")


def verify_no_hallucinations(
    tailored: TailoredResume, master: MasterResume, posting: JobPosting | None = None
) -> AuditResult:
    """Auditoria determinística do currículo gerado contra o currículo mestre."""
    auditor = _Auditor(master=master, posting=posting)

    # Skills: cada item precisa existir no inventário.
    for g_index, group in enumerate(tailored.skills):
        for item in group.items:
            auditor.checked += 1
            if _norm(item) not in auditor.inventory:
                auditor.flag(f"skills[{g_index}].{group.category}", item, "skill ausente no skills_inventory")

    # Experiências: id existente + empresa/cargo/período idênticos + texto auditado.
    for index, exp in enumerate(tailored.experiences):
        source = auditor.experiences.get(exp.id)
        prefix = f"experiences[{index}]"
        auditor.checked += 1
        if source is None:
            auditor.flag(f"{prefix}.id", exp.id, "experiência inexistente no currículo mestre")
            auditor.check_text(f"{prefix}.organization", exp.organization)
            continue
        auditor.expect_equal(f"{prefix}.organization", exp.organization, source.organization)
        auditor.expect_equal(f"{prefix}.role", exp.role, source.role)
        auditor.expect_equal(f"{prefix}.period", exp.period, source.period)
        for b_index, bullet in enumerate(exp.bullets):
            auditor.check_text(f"{prefix}.bullets[{b_index}]", bullet)

    # Projetos.
    for index, proj in enumerate(tailored.projects):
        source = auditor.projects.get(proj.id)
        prefix = f"projects[{index}]"
        auditor.checked += 1
        if source is None:
            auditor.flag(f"{prefix}.id", proj.id, "projeto inexistente no currículo mestre")
            continue
        auditor.expect_equal(f"{prefix}.name", proj.name, source.name)
        auditor.expect_equal(f"{prefix}.period", proj.period, source.period)
        auditor.expect_equal(f"{prefix}.subtitle", proj.subtitle, source.subtitle)
        auditor.expect_equal(f"{prefix}.repo", proj.repo or "", source.repo or "")
        for b_index, bullet in enumerate(proj.bullets):
            auditor.check_text(f"{prefix}.bullets[{b_index}]", bullet)

    # Resumo: mesmas regras de texto (empresa da vaga pode aparecer como objetivo).
    auditor.check_text("summary", tailored.summary, forbid_target_company=False)

    if not tailored.experiences:
        auditor.flag("experiences", "[]", "nenhuma experiência incluída")

    return AuditResult(passed=not auditor.issues, issues=auditor.issues, checked_terms=auditor.checked)


# --------------------------------------------------------------------------- #
# Orquestração do Estágio B + guardrail + renderização
# --------------------------------------------------------------------------- #
@dataclass
class GenerationOutcome:
    job_id: int
    status: str
    attempts: int
    audit: AuditResult
    tailored: TailoredResume | None
    pdf_path: str | None = None
    tex_path: str | None = None
    diff_path: str | None = None
    message: str = ""
    audit_history: list[AuditResult] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "attempts": self.attempts,
            "audit": self.audit.model_dump(),
            "audit_history": [a.model_dump() for a in self.audit_history],
            "pdf_path": self.pdf_path,
            "tex_path": self.tex_path,
            "diff_path": self.diff_path,
            "message": self.message,
        }


def generate_for_job(
    job_id: int,
    settings: LLMSettings | None = None,
    *,
    force: bool = False,
    db_path=None,
) -> GenerationOutcome:
    """Gera o currículo sob medida de uma vaga triada (com retry anti-alucinação)."""
    from app import renderer  # import tardio: evita ciclo e acelera o import do módulo

    settings = settings or db.get_settings(db_path)
    job = db.get_job(job_id, db_path)
    if job is None:
        raise LLMError(f"Vaga #{job_id} não encontrada.")
    if not job.get("posting") or not job.get("match"):
        raise LLMError(f"A vaga #{job_id} ainda não foi triada.")
    posting = JobPosting.model_validate(job["posting"])
    match = MatchAnalysis.model_validate(job["match"])
    if match.score < settings.min_score and not force:
        raise LLMError(
            f"Score {match.score}% abaixo do corte ({settings.min_score}%). Use force=true para gerar mesmo assim."
        )

    master = load_master_resume()
    history: list[AuditResult] = []
    feedback: AuditResult | None = None
    tailored: TailoredResume | None = None
    max_attempts = 1 + settings.max_hallucination_retries

    for attempt in range(1, max_attempts + 1):
        tailored = tailor_resume(master, posting, match, settings, feedback)
        audit = verify_no_hallucinations(tailored, master, posting)
        history.append(audit)
        if audit.passed:
            break
        logger.warning("Vaga #%s: tentativa %s reprovada no guardrail: %s", job_id, attempt, audit.summary())
        feedback = audit

    final_audit = history[-1]
    assert tailored is not None
    output_dir = renderer.job_output_dir_for(job_id, posting)
    diff_md = renderer.build_diff_report(tailored, final_audit, posting, match, history)
    diff_path = renderer.write_diff_report(output_dir, diff_md)

    if not final_audit.passed:
        db.upsert_application(
            job_id, tailored=tailored, audit=final_audit, diff_path=str(diff_path), db_path=db_path
        )
        db.update_job(
            job_id, status="bloqueada",
            error=f"Guardrail anti-alucinação reprovou {len(history)} tentativa(s). PDF bloqueado.",
            db_path=db_path,
        )
        return GenerationOutcome(
            job_id, "bloqueada", len(history), final_audit, tailored, diff_path=str(diff_path),
            message="PDF bloqueado: termos não comprovados pelo currículo mestre persistiram após os retries.",
            audit_history=history,
        )

    render = renderer.render_resume(master, tailored, output_dir)
    db.upsert_application(
        job_id,
        tailored=tailored,
        audit=final_audit,
        tex_path=str(render.tex_path),
        pdf_path=str(render.pdf_path) if render.pdf_path else None,
        diff_path=str(diff_path),
        db_path=db_path,
    )
    db.update_job(job_id, status="gerada", error=render.error, db_path=db_path)
    return GenerationOutcome(
        job_id,
        "gerada",
        len(history),
        final_audit,
        tailored,
        pdf_path=str(render.pdf_path) if render.pdf_path else None,
        tex_path=str(render.tex_path),
        diff_path=str(diff_path),
        message=render.error or "Currículo gerado com sucesso.",
        audit_history=history,
    )
