"""Motor de renderização: escape LaTeX + Jinja2 (``\\VAR{}``/``\\BLOCK{}``) + ``pdflatex``.

Todo valor injetado no template passa por ``latex_escape`` automaticamente
(``finalize`` do ambiente Jinja). URLs usam o filtro ``|url`` (escape próprio
para ``\\href``). Assim nenhum texto vindo do LLM consegue injetar comandos
LaTeX.

Saídas por vaga (``outputs/job_<id>_<slug>/``):
    * ``curriculo.tex``  — sempre gerado;
    * ``curriculo.pdf``  — se o ``pdflatex`` estiver disponível e compilar;
    * ``diff_report.md`` — relatório do que mudou + auditoria anti-alucinação.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from app.config import RESUME_TEMPLATE_PATH, get_config
from app.schemas import AuditResult, JobPosting, MasterResume, MatchAnalysis, TailoredResume

TEX_FILENAME = "curriculo.tex"
PDF_FILENAME = "curriculo.pdf"
DIFF_FILENAME = "diff_report.md"
COMPILE_TIMEOUT = 180


class LatexSafe(str):
    """String já escapada/segura para LaTeX (não é escapada de novo)."""


_LATEX_SPECIALS = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "<": r"\textless{}",
    ">": r"\textgreater{}",
    "|": r"\textbar{}",
}
_LATEX_RE = re.compile("|".join(re.escape(k) for k in _LATEX_SPECIALS))
# Caracteres Unicode comuns que o pdflatex (utf8 + T1) não conhece.
_UNICODE_REPLACEMENTS = {
    "•": r"\textbullet{}",
    "…": r"\ldots{}",
    "→": r"$\rightarrow$",
    "←": r"$\leftarrow$",
    " ": "~",
    "​": "",
    "✓": "",
    "✔": "",
}


def latex_escape(value: Any) -> str:
    """Escapa caracteres especiais do LaTeX (``& % $ # _ { }`` e afins)."""
    if value is None:
        return ""
    if isinstance(value, LatexSafe):
        return value
    text = unicodedata.normalize("NFC", str(value))
    text = _LATEX_RE.sub(lambda m: _LATEX_SPECIALS[m.group(0)], text)
    for char, replacement in _UNICODE_REPLACEMENTS.items():
        text = text.replace(char, replacement)
    # remove emojis e símbolos fora do BMP que quebrariam a compilação
    text = "".join(ch for ch in text if ord(ch) < 0x10000 and unicodedata.category(ch) != "So")
    return text


def latex_url(value: Any) -> LatexSafe:
    """Escape para o 1º argumento de ``\\href``: só ``% # \\ { }`` e espaços."""
    text = str(value or "").strip()
    text = text.replace("\\", "/").replace("{", "%7B").replace("}", "%7D").replace(" ", "%20")
    # dentro de \href, '%' e '#' precisam ser escapados (inclusive os %7B/%20 acima)
    text = text.replace("%", r"\%").replace("#", r"\#")
    return LatexSafe(text)


def display_url(value: Any) -> str:
    """Rótulo legível de uma URL: sem esquema, ``www.`` e barra final."""
    text = re.sub(r"^https?://(www\.)?", "", str(value or "").strip(), flags=re.IGNORECASE)
    return text.rstrip("/")


def latex_join(values: Any, separator: str = ", ") -> LatexSafe:
    """Escapa cada item e junta com um separador LaTeX literal."""
    return LatexSafe(separator.join(latex_escape(v) for v in (values or [])))


def _finalize(value: Any) -> Any:
    if isinstance(value, LatexSafe):
        return value
    if isinstance(value, (int, float)):
        return value
    return latex_escape(value)


def build_environment(template_dir: Path | None = None) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(template_dir or RESUME_TEMPLATE_PATH.parent)),
        block_start_string=r"\BLOCK{",
        block_end_string="}",
        variable_start_string=r"\VAR{",
        variable_end_string="}",
        comment_start_string=r"\#{",
        comment_end_string="}",
        line_statement_prefix=None,
        line_comment_prefix=None,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,
        keep_trailing_newline=True,
        undefined=StrictUndefined,
        finalize=_finalize,
    )
    env.filters["url"] = latex_url
    env.filters["display_url"] = display_url
    env.filters["latex_join"] = latex_join
    return env


# --------------------------------------------------------------------------- #
# Contexto e renderização
# --------------------------------------------------------------------------- #
def build_context(master: MasterResume, tailored: TailoredResume) -> dict[str, Any]:
    """Monta o contexto do template: dados fixos do mestre + conteúdo adaptado."""
    projects_by_id = master.project_by_id()
    projects = []
    for proj in tailored.projects:
        source = projects_by_id.get(proj.id)
        data = proj.model_dump()
        if source is not None:
            data["repo"] = source.repo  # URL sempre vem do mestre
        projects.append(data)
    return {
        "personal_info": master.personal_info.model_dump(),
        "education": [e.model_dump() for e in master.education],
        "complementary_education": list(master.complementary_education),
        "summary": tailored.summary,
        "skills": [g.model_dump() for g in tailored.skills if g.items],
        "experiences": [e.model_dump() for e in tailored.experiences],
        "projects": projects,
    }


def render_tex(master: MasterResume, tailored: TailoredResume, template_path: Path | None = None) -> str:
    template_path = template_path or RESUME_TEMPLATE_PATH
    env = build_environment(template_path.parent)
    template = env.get_template(template_path.name)
    return template.render(**build_context(master, tailored))


def find_pdflatex() -> str | None:
    configured = get_config().pdflatex_bin
    candidate = Path(configured)
    if candidate.is_absolute() and candidate.is_file():
        return str(candidate)
    return shutil.which(configured)


def pdflatex_install_hint() -> str:
    if sys.platform == "win32":
        return "Instale o MiKTeX (https://miktex.org/download) e reinicie o terminal, ou defina PDFLATEX_BIN no .env."
    if sys.platform == "darwin":
        return "Instale o MacTeX (brew install --cask mactex-no-gui) ou defina PDFLATEX_BIN no .env."
    return (
        "Instale o TeX Live: sudo apt install texlive-latex-extra texlive-lang-portuguese "
        "(Debian/Ubuntu) ou defina PDFLATEX_BIN no .env."
    )


def latex_status() -> dict[str, Any]:
    path = find_pdflatex()
    return {"available": bool(path), "path": path, "hint": None if path else pdflatex_install_hint()}


def _extract_latex_errors(log_text: str, limit: int = 8) -> str:
    lines = log_text.splitlines()
    errors: list[str] = []
    for index, line in enumerate(lines):
        if line.startswith("!"):
            snippet = " ".join(l.strip() for l in lines[index : index + 3] if l.strip())
            errors.append(snippet)
            if len(errors) >= limit:
                break
    return "\n".join(errors)


def compile_pdf(tex_path: Path) -> tuple[Path | None, str | None]:
    """Compila ``tex_path`` com pdflatex. Retorna ``(pdf_path, erro)``."""
    binary = find_pdflatex()
    if not binary:
        return None, f"pdflatex não encontrado. {pdflatex_install_hint()} O arquivo .tex foi gerado."
    workdir = tex_path.parent
    command = [binary, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", tex_path.name]
    try:
        completed = subprocess.run(
            command, cwd=workdir, capture_output=True, timeout=COMPILE_TIMEOUT,
            text=True, encoding="utf-8", errors="replace", check=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"pdflatex excedeu {COMPILE_TIMEOUT}s (MiKTeX pode estar aguardando instalar pacotes)."
    except OSError as exc:
        return None, f"Falha ao executar pdflatex: {exc}"
    pdf_path = tex_path.with_suffix(".pdf")
    if completed.returncode != 0 or not pdf_path.is_file():
        log_path = tex_path.with_suffix(".log")
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else completed.stdout
        details = _extract_latex_errors(log_text) or completed.stdout[-1500:]
        return None, f"Erro de compilação LaTeX:\n{details}"
    for suffix in (".aux", ".out"):
        aux = tex_path.with_suffix(suffix)
        if aux.exists():
            aux.unlink()
    return pdf_path, None


@dataclass
class RenderResult:
    tex_path: Path
    pdf_path: Path | None
    error: str | None = None


def render_resume(master: MasterResume, tailored: TailoredResume, output_dir: Path) -> RenderResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    tex_path = output_dir / TEX_FILENAME
    tex_path.write_text(render_tex(master, tailored), encoding="utf-8")
    stale_pdf = output_dir / PDF_FILENAME
    if stale_pdf.exists():
        stale_pdf.unlink()
    pdf_path, error = compile_pdf(tex_path)
    return RenderResult(tex_path=tex_path, pdf_path=pdf_path, error=error)


# --------------------------------------------------------------------------- #
# Diretórios e diff_report
# --------------------------------------------------------------------------- #
def slugify(text: str, max_length: int = 40) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text).strip("-").lower()
    return slug[:max_length].strip("-") or "vaga"


def job_output_dir_for(job_id: int, posting: JobPosting | None = None) -> Path:
    label = ""
    if posting is not None:
        label = slugify(f"{posting.company or ''} {posting.title}")
    name = f"job_{int(job_id)}" + (f"_{label}" if label else "")
    path = get_config().outputs_dir / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def build_diff_report(
    tailored: TailoredResume,
    audit: AuditResult,
    posting: JobPosting,
    match: MatchAnalysis,
    history: list[AuditResult] | None = None,
) -> str:
    history = history or [audit]
    status = "APROVADO" if audit.passed else "REPROVADO — PDF bloqueado"
    lines = [
        f"# Relatório de adaptação — {posting.title}",
        "",
        f"- **Empresa:** {posting.company or 'não informada'}",
        f"- **Local / modalidade:** {posting.location or 'não informado'} / {posting.modality}",
        f"- **Score de aderência:** {match.score}% ({match.recommendation})",
        f"- **Guardrail anti-alucinação:** {status} após {len(history)} tentativa(s), "
        f"{audit.checked_terms} verificações",
        "",
        "## Justificativa do score",
        "",
        match.justification or "_sem justificativa_",
        "",
    ]
    if match.matched_skills:
        lines += ["**Skills atendidas:** " + ", ".join(match.matched_skills), ""]
    if match.missing_skills:
        lines += ["**Skills ausentes no currículo mestre:** " + ", ".join(match.missing_skills), ""]
    lines += ["---", "", tailored.diff_report.strip() or "_O modelo não forneceu diff_report._", ""]
    lines += ["---", "", "## Auditoria determinística", ""]
    for index, result in enumerate(history, start=1):
        verdict = "aprovada" if result.passed else "reprovada"
        lines.append(f"### Tentativa {index}: {verdict} ({result.checked_terms} verificações)")
        if result.issues:
            lines.append("")
            lines += [f"- `{i.field}` — **{i.value}**: {i.reason}" for i in result.issues]
        lines.append("")
    return "\n".join(lines)


def write_diff_report(output_dir: Path, markdown: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / DIFF_FILENAME
    path.write_text(markdown, encoding="utf-8")
    return path
