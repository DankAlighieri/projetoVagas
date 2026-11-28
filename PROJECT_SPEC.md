# Especificação Técnica — AutoResume & Job Matcher

## 1. Visão Geral e Arquitetura
Aplicação **Web Local (`http://localhost:8000`)** desenvolvida em **Python 3.11+**, multiplataforma (Linux e Windows), para coleta de vagas de estágio, triagem automatizada a custo zero, adaptação de currículos sem alucinação e gestão de candidaturas.

### Stack Obrigatória
- **Backend:** FastAPI, Uvicorn, Pydantic v2, SQLite (`sqlite3`).
- **Frontend:** SPA embutida em HTML5 + Tailwind CSS (CDN) + Alpine.js (CDN) servida pelo FastAPI.
- **Scraping:** `Crawl4AI` / `Playwright` (conversão para Markdown limpo antes de acionar LLMs).
- **Roteamento de LLMs (`litellm`):**
  - **Estágio A (Triagem & Score — Custo Zero):** `gemini/gemini-2.5-flash` (Google AI Studio Free Tier, com *rate limit* de ~4s entre chamadas) e *fallback* automático para `ollama/qwen2.5:7b` local.
  - **Estágio B (Reescrita Cirúrgica):** `anthropic/claude-sonnet-5-5` (acionado apenas para vagas com score >= corte configurado, padrão `65%`).
- **Geração de PDF:** Jinja2 (delimitadores `\VAR{}` e `\BLOCK{}`) + `pdflatex` via `subprocess`.

---

## 2. Regras Críticas de Negócio e Segurança
1. **Zero Alucinação (Guardrail Determinístico):** O LLM nunca pode inventar tecnologias, empresas, cargos, datas ou métricas ausentes no `data/master_resume.json`. A função `verify_no_hallucinations` valida o JSON gerado antes da compilação LaTeX.
2. **LaTeX Seguro:** O LLM preenche apenas campos de texto puro no schema Pydantic. O `renderer.py` faz o escape de caracteres especiais (`&`, `%`, `$`, `#`, `_`, `{`, `}`) antes de injetar no `.tex.j2`.
3. **Portabilidade Linux/Windows:** Usar `pathlib.Path` em todos os acessos a arquivos. Não usar caminhos fixos com `/` ou `\`.

---

## 3. Fonte da Verdade: Currículo Mestre (`data/master_resume.json`)

Cada pessoa que usa o app cadastra o **próprio** currículo mestre pela aba *Currículo mestre*
(ou colocando o arquivo em `data/master_resume.json`). Esse arquivo contém dados pessoais e
**não é versionado** (está no `.gitignore`).

O repositório traz apenas um modelo fictício: [`data/master_resume.example.json`](data/master_resume.example.json).
O schema é validado por `MasterResume` em `app/schemas.py`:

| Campo | Conteúdo |
|---|---|
| `personal_info` | `name`, `location`, `phone`, `email`, `linkedin`, `github`, `languages[]` (`language`, `proficiency`) |
| `education[]` | `degree`, `institution`, `period` |
| `complementary_education[]` | lista de cursos (texto) |
| `skills_inventory` | `languages`, `frontend`, `backend_and_apis`, `ai_and_computer_vision`, `embedded_and_electronics`, `databases`, `devops_and_tools`, `software_engineering` (listas de texto) |
| `experiences[]` | `id` (único, `[A-Za-z0-9_-]`), `organization`, `role`, `period`, `domains[]`, `bullets[]` |
| `projects[]` | `id` (único), `name`, `subtitle`, `period`, `repo` (URL ou `null`), `domains[]`, `bullets[]` |

Regra: tudo o que o LLM pode escrever no currículo adaptado precisa existir neste arquivo; o
guardrail `verify_no_hallucinations` bloqueia o PDF caso contrário.
