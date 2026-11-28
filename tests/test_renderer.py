import re

import pytest

from app import renderer
from tests.factories import faithful_tailored, ml_match, ml_posting


def test_latex_escape_specials():
    assert renderer.latex_escape("R&D 100% $5 #1 a_b {x} ~^\\") == (
        r"R\&D 100\% \$5 \#1 a\_b \{x\} \textasciitilde{}\textasciicircum{}\textbackslash{}"
    )
    assert renderer.latex_escape("ok 🚀") == "ok "


def test_url_and_display_filters():
    assert renderer.latex_url("https://x.com/a b?q=1%#top") == r"https://x.com/a\%20b?q=1\%\#top"
    assert renderer.display_url("https://www.linkedin.com/in/fulano/") == "linkedin.com/in/fulano"


def test_render_tex_escapes_llm_text_and_keeps_master_urls(master):
    t = faithful_tailored(master, summary="Injeção \\input{/etc/passwd} & 50% _teste_")
    t.projects[0].repo = "https://malicioso.example"  # repo sempre vem do mestre
    tex = renderer.render_tex(master, t)
    assert r"\textbackslash{}input\{/etc/passwd\} \& 50\% \_teste\_" in tex
    assert "malicioso" not in tex
    assert r"\href{https://github.com/perfil-exemplo/classificador}{repositório}" in tex
    assert "MARIA EXEMPLO DA SILVA" in tex and r"\definecolor{heading}{HTML}{007D80}" in tex
    assert r"\VAR{" not in tex and r"\BLOCK{" not in tex
    # quebras de linha LaTeX precisam de duas barras (uma só abre modo matemático em "\[")
    assert r"MARIA EXEMPLO DA SILVA}\\[4pt]" in tex
    assert re.search(r"\{maria\.exemplo@example\.com\}\s*\\\\\n", tex)  # quebra contato -> links
    assert tex.count(r"\begin{itemize}") == tex.count(r"\end{itemize}")
    assert r"Curso de Introdução a Machine Learning \textbullet{} Curso de Sistemas" in tex
    assert tex.rstrip().endswith(r"\end{document}")


def test_render_resume_without_pdflatex(master, tmp_path, monkeypatch):
    monkeypatch.setattr(renderer, "find_pdflatex", lambda: None)
    result = renderer.render_resume(master, faithful_tailored(master), tmp_path)
    assert result.tex_path.is_file() and result.pdf_path is None
    assert "pdflatex não encontrado" in result.error


@pytest.mark.skipif(renderer.find_pdflatex() is None, reason="pdflatex não instalado")
def test_render_resume_compiles_pdf(master, tmp_path):
    result = renderer.render_resume(master, faithful_tailored(master), tmp_path)
    assert result.error is None, result.error
    assert result.pdf_path and result.pdf_path.read_bytes()[:4] == b"%PDF"


def test_diff_report_contains_audit(master):
    from app.llm_pipeline import verify_no_hallucinations

    t = faithful_tailored(master)
    audit = verify_no_hallucinations(t, master, ml_posting())
    md = renderer.build_diff_report(t, audit, ml_posting(), ml_match())
    assert "APROVADO" in md and "Score de aderência:** 82%" in md and "Tentativa 1: aprovada" in md
