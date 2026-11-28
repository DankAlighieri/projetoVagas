# AutoResume & Job Matcher

Aplicação web local (`http://localhost:8000`) que coleta vagas de estágio, faz triagem a custo zero
(Gemini Free Tier → fallback Ollama), adapta o currículo com Claude **sem alucinação** (guardrail
determinístico contra `data/master_resume.json`) e gera PDF via LaTeX.

Especificação: [`PROJECT_SPEC.md`](PROJECT_SPEC.md) · Progresso: [`BACKLOG.md`](BACKLOG.md)

## Setup (Linux e Windows)

```bash
python -m venv .venv
# Linux:   source .venv/bin/activate
# Windows: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
cp .env.example .env        # Windows: copy .env.example .env
```

Requisitos externos:

| Componente | Para quê | Instalação |
|---|---|---|
| `pdflatex` | compilar o PDF | Linux: `sudo apt install texlive-latex-extra texlive-lang-portuguese` · Windows: [MiKTeX](https://miktex.org/download) |
| Ollama (opcional) | fallback local da triagem | [ollama.com](https://ollama.com) → `ollama pull qwen2.5:7b` |
| Chave Gemini | triagem (Estágio A) | [Google AI Studio](https://aistudio.google.com/apikey) |
| Chave Anthropic | reescrita (Estágio B) | [Console Anthropic](https://console.anthropic.com/) |

As chaves podem ir no `.env` ou ser cadastradas na aba **Configuração de LLMs** (ficam no SQLite
local `data/autoresume.db`, ignorado pelo Git).

## Seu currículo mestre

Cada pessoa cadastra o **próprio** currículo. Na primeira execução, a aba **Currículo mestre** oferece
"Começar pelo modelo de exemplo" ou "Importar arquivo JSON". O arquivo salvo fica em
`data/master_resume.json` (configurável por `MASTER_RESUME_PATH`) e **não é versionado**: está no
`.gitignore`, pois contém dados pessoais. O repositório traz só o modelo fictício
`data/master_resume.example.json`. Para levar seu currículo a outro computador, use o botão
**Exportar** e depois **Importar JSON** na outra máquina.

## Executar

```bash
python -m app.main
# ou, em desenvolvimento:
uvicorn app.main:app --reload
```

Abra `http://localhost:8000`.

## Testes

```bash
python -m pytest -q
```

Os testes usam LLMs simulados (sem custo e sem rede externa) e um banco temporário. O teste de
ponta a ponta (`tests/test_e2e.py`) sobe um servidor HTTP local com 2 vagas e exercita
coleta (Crawl4AI/Chromium) → triagem → guardrail com retry → `.tex`/PDF → API.
O teste de compilação PDF é pulado automaticamente quando o `pdflatex` não está instalado.

## Estrutura

```
app/
  config.py        caminhos portáveis (pathlib) e leitura do .env
  schemas.py       modelos Pydantic (currículo mestre, vaga, score, currículo adaptado, auditoria)
  database.py      SQLite: jobs, applications, settings
  scraper.py       Crawl4AI/httpx → Markdown limpo + hash SHA-256 (dedup)
  llm_pipeline.py  triagem (Gemini/Ollama), reescrita (Claude) e verify_no_hallucinations
  renderer.py      escape LaTeX, Jinja2 (\VAR{} / \BLOCK{}), pdflatex, diff_report.md
  main.py          API FastAPI + serve a SPA
templates/
  index.html                SPA (Tailwind + Alpine.js)
  resume_template.tex.j2    template do currículo (#007D80)
data/master_resume.json     fonte da verdade
outputs/                    PDFs, .tex e diff_report.md gerados (ignorados pelo Git)
```
