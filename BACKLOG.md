# Backlog & Controle de Progresso — AutoResume & Job Matcher

> **Instrução para o Agente:** Este arquivo é a fonte de verdade sobre o andamento do projeto. Mantenha-o atualizado a cada entrega para permitir a troca contínua entre computadores (Linux / Windows).
> **Legenda:** `[ ]` Pendente | `[~]` Em andamento | `[x]` Concluído | `[!]` Bloqueado

---

## Épico 0: Setup, Portabilidade Multi-PC e Dados Base
- [x] **0.1. Estrutura e Portabilidade SO:** Criar árvore de diretórios (`app/`, `templates/`, `data/`, `outputs/`), `.gitignore` (ignorando `.env`, `data/*.db`, `outputs/*.pdf`, `__pycache__`, `.venv/`) e `.env.example`. Garantir que todos os caminhos usem `pathlib.Path` (compatível com Linux e Windows).
  - *Arquivos:* `app/__init__.py`, `app/config.py`, `.gitignore`, `.env.example`, `data/.gitkeep`, `outputs/.gitkeep`.
- [x] **0.2. Requisitos e Dependências:** Gerar `requirements.txt` (`fastapi`, `uvicorn`, `pydantic`, `litellm`, `crawl4ai`, `playwright`, `jinja2`, `python-dotenv`, `httpx`).
  - *Arquivos:* `requirements.txt`.
- [x] **0.3. Fonte da Verdade (`data/master_resume.json`):** Salvar o JSON completo do Currículo Mestre conforme definido na Seção 3 do `PROJECT_SPEC.md`.
  - *Arquivos:* `data/master_resume.json`.
- [x] **0.4. Template LaTeX (`templates/resume_template.tex.j2`):** Criar o template Jinja2 com delimitadores seguros (`\VAR{}` e `\BLOCK{}`) preservando a identidade visual (`#007D80`).
  - *Arquivos:* `templates/resume_template.tex.j2` (corpo completo; filtros `|url`, `|display_url`, `|latex_join` providos pelo renderer).

## Épico 1: Camada de Dados e Schemas (Pydantic + SQLite)
- [x] **1.1. Schemas Pydantic (`app/schemas.py`):** Definir `JobPosting`, `MatchAnalysis`, `TailoredResume`, `AuditResult`, `LLMSettings` e `ApplicationUpdate`.
  - *Arquivos:* `app/schemas.py` (+ `MasterResume`, `TriageResult`, `LLMSettingsUpdate`, `ScanRequest`, `ApplicationCreate`).
- [x] **1.2. Banco de Dados SQLite (`app/database.py`):** Criar inicialização automática das tabelas `jobs`, `applications` e `settings` (persistindo chaves de API, modelo de triagem, modelo de reescrita e score mínimo de corte), com operações CRUD limpas.
  - *Arquivos:* `app/database.py`, `tests/conftest.py`, `tests/test_database.py`.

## Épico 2: Coleta de Vagas (Scraping Limpo & Deduplicação)
- [x] **2.1. Extrator de Conteúdo (`app/scraper.py`):** Implementar coleta via `Crawl4AI` / `Playwright` convertendo páginas de vagas em Markdown limpo (sem HTML bruto) e gerando hash SHA-256 para evitar reprocessamento de vagas duplicadas no SQLite.
  - *Arquivos:* `app/scraper.py` (Crawl4AI + fallback httpx/HTML->Markdown da stdlib; `content_hash` SHA-256 normalizado; dedup por URL e por hash), `tests/test_scraper.py`.
- [x] **2.2. Suporte a Lote e Fontes:** Permitir ingestão via lista de URLs diretas ou URLs de busca configuradas na interface.
  - *Arquivos:* `app/scraper.py` (`ingest_batch`, `discover_from_search`, `extract_job_links`; URLs de busca salvas em `settings.search_urls`).

## Épico 3: Pipeline de IA Híbrido & Guardrail Anti-Alucinação
- [x] **3.1. Estágio A — Triagem Custo Zero (`app/llm_pipeline.py`):** Integrar `litellm` usando `gemini/gemini-2.5-flash` (Google AI Studio Free Tier, com *rate limit* seguro) e *fallback* automático para `ollama/qwen2.5:7b` caso ocorra erro de cota ou ausência de chave. Extrair `JobPosting` e calcular `MatchAnalysis` (score 0–100%).
  - *Arquivos:* `app/llm_pipeline.py` (`triage_job`, `triage_and_store`, rate limiter 4s, fallback Gemini -> Ollama, pós-processamento que remove skills/ids inexistentes).
- [x] **3.2. Estágio B — Reescrita Cirúrgica (`app/llm_pipeline.py`):** Para vagas com score `>= min_score`, acionar `anthropic/claude-sonnet-5-5` com System Prompt estrito para gerar `TailoredResume` + `diff_report`.
  - *Arquivos:* `app/llm_pipeline.py` (`tailor_resume`, `generate_for_job`; sem `temperature` para o Claude Sonnet 5.5).
- [x] **3.3. Validador Determinístico (`verify_no_hallucinations`):** Implementar auditoria em Python que cruza todas as *hard skills*, empresas, cargos e datas gerados contra `data/master_resume.json`. Bloquear PDF e disparar retry automático (até 2x) caso detecte termo inventado.
  - *Arquivos:* `app/llm_pipeline.py` (`verify_no_hallucinations`), `tests/test_guardrail.py`, `tests/factories.py`.

## Épico 4: Motor de Renderização PDF (LaTeX + Diff)
- [x] **4.1. Sanitização e Compilação (`app/renderer.py`):** Implementar função de escape de caracteres especiais do LaTeX (`&`, `%`, `$`, `#`, `_`, `{`, `}`), renderizar `resume_template.tex.j2`, compilar via `pdflatex` (tratando ausência do TeX Live/MiKTeX com mensagem clara na UI) e salvar `diff_report.md` + PDF em `outputs/`.
  - *Arquivos:* `app/renderer.py`, `tests/test_renderer.py` (compilação real do PDF ainda não validada: este PC não tem pdflatex).

## Épico 5: Backend FastAPI & Frontend Web Local (`localhost:8000`)
- [ ] **5.1. Endpoints REST (`app/main.py`):** Criar rotas para:
  - Disparar scraping/triagem (com status de progresso).
  - Listar, filtrar e arquivar vagas disponíveis.
  - Acionar geração de currículo sob medida para uma vaga específica.
  - Servir arquivos PDF compilados e `diff_report.md`.
  - Gerenciar pipeline de vagas inscritas (mudar status, editar anotações).
  - Ler/salvar configurações de LLMs e testar conexão com Gemini, Ollama e Anthropic.
  - Ler/editar `data/master_resume.json` com validação Pydantic.
- [ ] **5.2. Interface SPA (`templates/index.html`):** Construir frontend responsivo em **HTML5 + Tailwind CSS + Alpine.js** com as 4 abas:
  1. *Dashboard Vagas Disponíveis* (KPIs, barra de varredura, tabela com badges de score, modal dividido PDF `<iframe>` + Diff).
  2. *Dashboard Vagas Inscritas* (Pipeline/Kanban com status, link para o PDF exato enviado e anotações).
  3. *Configuração de LLMs* (Chaves mascaradas, seletores de modelo, slider de score mínimo, botão "Testar Conexão").
  4. *Editor do Currículo Mestre* (Validação em tempo real).

## Épico 6: Testes End-to-End e Refinamento
- [ ] **6.1. Teste de Ponta a Ponta:** Validar fluxo completo com 2 vagas reais (1 aprovada `>= 65%` e 1 descartada `< 65%`), checando bloqueio anti-alucinação e compilação PDF.

---

## Log de Sessões / Handoff entre PCs
> *O agente deve registrar aqui o resumo técnico ao final de cada sessão.*

- **Sessão 0 (Setup Inicial):** Especificação e backlog gerados. Pronto para iniciar o Épico 0.
- **Sessão 1 (Windows — Tarefa 0.1 concluída):** Criada a árvore `app/`, `data/`, `outputs/` (com `.gitkeep`; `templates/` já existia). `.gitignore` ignora `.env`, `data/*.db`, `outputs/*`, auxiliares LaTeX, `__pycache__`, `.venv/`. `.env.example` lista chaves (Gemini/Anthropic), modelos, `OLLAMA_API_BASE`, `MIN_SCORE=65`, host/porta. `app/config.py` centraliza **todos** os caminhos via `pathlib.Path` (`BASE_DIR`, `DATA_DIR`, `MASTER_RESUME_PATH`, `RESUME_TEMPLATE_PATH`, `INDEX_HTML_PATH`, etc.), `get_config()` (lê `.env` com python-dotenv ou parser interno de fallback), `ensure_directories()` e `job_output_dir(job_id)` (sanitiza o id). Módulos futuros devem importar caminhos daqui. Smoke test OK em Python 3.11. Obs.: a pasta ainda não é um repositório Git — rodar `git init` antes do primeiro push. **Próximo:** 0.2 (`requirements.txt`).
- **Sessão 2 (Windows — Tarefa 0.2 concluída):** `requirements.txt` criado com faixas compatíveis (mínimo = versão atual do PyPI em 2026-11-28, teto na próxima major): `fastapi 0.165`, `uvicorn[standard] 0.54`, `pydantic 2.14`, `jinja2 3.1.6`, `python-dotenv 1.2.4`, `httpx 0.29`, `litellm 1.111`, `crawl4ai 0.9.6`, `playwright 1.65.2`. Resolução validada com `pip install --dry-run` (112 pacotes, sem conflitos) — nada foi instalado ainda. Setup em cada PC: criar `.venv`, `pip install -r requirements.txt` e `python -m playwright install chromium`; `pdflatex` (TeX Live/MiKTeX) é requisito externo. Dica Windows: se o pip quebrar com `UnicodeEncodeError` no console, usar `PYTHONIOENCODING=utf-8`. **Próximo:** 0.3 (`data/master_resume.json`).
- **Sessão 3 (Windows — Tarefa 0.3 concluída):** `data/master_resume.json` gerado por extração programática da Seção 3 do `PROJECT_SPEC.md` (sem transcrição manual), em UTF-8 sem BOM, indent 2, acentos preservados. Estrutura: `personal_info`, `education`, `complementary_education`, `skills_inventory` (8 categorias, 61 skills), `experiences` (6) e `projects` (7), com 13 ids únicos. **Correção aplicada:** os 6 campos de URL (`personal_info.linkedin`, `personal_info.github` e `repo` de 4 projetos) vinham no spec no formato Markdown `[url](url)` (resíduo de copiar e colar); foram salvos como URL pura para não quebrar `\href{}` no LaTeX nem o validador anti-alucinação. Todo o resto é idêntico ao spec (verificado campo a campo). Obs.: no `PROJECT_SPEC.md` o bloco ```json da Seção 3 não tem cerca de fechamento, e as URLs lá continuam no formato antigo; `data/master_resume.json` passa a ser a fonte da verdade. **Próximo:** 0.4 (completar `templates/resume_template.tex.j2`; hoje o arquivo só tem o preâmbulo, cores e o comando `\entry`).
