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
  - *Arquivos:* `app/renderer.py`, `tests/test_renderer.py`. Compilação real validada com MiKTeX 25.12 (pdfTeX 4.23) no Windows.

## Épico 5: Backend FastAPI & Frontend Web Local (`localhost:8000`)
- [x] **5.1. Endpoints REST (`app/main.py`):** Criar rotas para:
  - Disparar scraping/triagem (com status de progresso).
  - Listar, filtrar e arquivar vagas disponíveis.
  - Acionar geração de currículo sob medida para uma vaga específica.
  - Servir arquivos PDF compilados e `diff_report.md`.
  - Gerenciar pipeline de vagas inscritas (mudar status, editar anotações).
  - Ler/salvar configurações de LLMs e testar conexão com Gemini, Ollama e Anthropic.
  - Ler/editar `data/master_resume.json` com validação Pydantic.
  - *Arquivos:* `app/main.py` (rotas `/api/scan*`, `/api/jobs*` incl. `/manual`, `/generate`, `/pdf`, `/diff`, `/tex`; `/api/applications*`; `/api/settings*` + `/test/{gemini|ollama|anthropic}`; `/api/master-resume*`), `tests/test_api.py`, `.claude/launch.json`.
- [x] **5.2. Interface SPA (`templates/index.html`):** Construir frontend responsivo em **HTML5 + Tailwind CSS + Alpine.js** com as 4 abas:
  1. *Dashboard Vagas Disponíveis* (KPIs, barra de varredura, tabela com badges de score, modal dividido PDF `<iframe>` + Diff).
  2. *Dashboard Vagas Inscritas* (Pipeline/Kanban com status, link para o PDF exato enviado e anotações).
  3. *Configuração de LLMs* (Chaves mascaradas, seletores de modelo, slider de score mínimo, botão "Testar Conexão").
  4. *Editor do Currículo Mestre* (Validação em tempo real).
  - *Arquivos:* `templates/index.html` (4 abas; modal dividido PDF `<iframe>` + diff renderizado com marked + DOMPurify; Kanban com drag-and-drop; colar vaga manualmente).

## Épico 6: Testes End-to-End e Refinamento
- [~] **6.1. Teste de Ponta a Ponta:** Validar fluxo completo com 2 vagas reais (1 aprovada `>= 65%` e 1 descartada `< 65%`), checando bloqueio anti-alucinação e compilação PDF.
  - *Arquivos:* `tests/test_e2e.py`, `tests/fake_llm.py`. Versão automatizada (LLMs simulados, vagas servidas localmente e coletadas pelo Crawl4AI real) **passa**. Pendente: rodar com 2 vagas reais + chaves Gemini/Anthropic reais + pdflatex (este PC não tem pdflatex nem chaves).

---

## Log de Sessões / Handoff entre PCs
> *O agente deve registrar aqui o resumo técnico ao final de cada sessão.*

- **Sessão 0 (Setup Inicial):** Especificação e backlog gerados. Pronto para iniciar o Épico 0.
- **Sessão 1 (Windows — Tarefa 0.1 concluída):** Criada a árvore `app/`, `data/`, `outputs/` (com `.gitkeep`; `templates/` já existia). `.gitignore` ignora `.env`, `data/*.db`, `outputs/*`, auxiliares LaTeX, `__pycache__`, `.venv/`. `.env.example` lista chaves (Gemini/Anthropic), modelos, `OLLAMA_API_BASE`, `MIN_SCORE=65`, host/porta. `app/config.py` centraliza **todos** os caminhos via `pathlib.Path` (`BASE_DIR`, `DATA_DIR`, `MASTER_RESUME_PATH`, `RESUME_TEMPLATE_PATH`, `INDEX_HTML_PATH`, etc.), `get_config()` (lê `.env` com python-dotenv ou parser interno de fallback), `ensure_directories()` e `job_output_dir(job_id)` (sanitiza o id). Módulos futuros devem importar caminhos daqui. Smoke test OK em Python 3.11. Obs.: a pasta ainda não é um repositório Git — rodar `git init` antes do primeiro push. **Próximo:** 0.2 (`requirements.txt`).
- **Sessão 2 (Windows — Tarefa 0.2 concluída):** `requirements.txt` criado com faixas compatíveis (mínimo = versão atual do PyPI em 2026-11-28, teto na próxima major): `fastapi 0.165`, `uvicorn[standard] 0.54`, `pydantic 2.14`, `jinja2 3.1.6`, `python-dotenv 1.2.4`, `httpx 0.29`, `litellm 1.111`, `crawl4ai 0.9.6`, `playwright 1.65.2`. Resolução validada com `pip install --dry-run` (112 pacotes, sem conflitos) — nada foi instalado ainda. Setup em cada PC: criar `.venv`, `pip install -r requirements.txt` e `python -m playwright install chromium`; `pdflatex` (TeX Live/MiKTeX) é requisito externo. Dica Windows: se o pip quebrar com `UnicodeEncodeError` no console, usar `PYTHONIOENCODING=utf-8`. **Próximo:** 0.3 (`data/master_resume.json`).
- **Sessão 3 (Windows — Tarefa 0.3 concluída):** `data/master_resume.json` gerado por extração programática da Seção 3 do `PROJECT_SPEC.md` (sem transcrição manual), em UTF-8 sem BOM, indent 2, acentos preservados. Estrutura: `personal_info`, `education`, `complementary_education`, `skills_inventory` (8 categorias, 61 skills), `experiences` (6) e `projects` (7), com 13 ids únicos. **Correção aplicada:** os 6 campos de URL (`personal_info.linkedin`, `personal_info.github` e `repo` de 4 projetos) vinham no spec no formato Markdown `[url](url)` (resíduo de copiar e colar); foram salvos como URL pura para não quebrar `\href{}` no LaTeX nem o validador anti-alucinação. Todo o resto é idêntico ao spec (verificado campo a campo). Obs.: no `PROJECT_SPEC.md` o bloco ```json da Seção 3 não tem cerca de fechamento, e as URLs lá continuam no formato antigo; `data/master_resume.json` passa a ser a fonte da verdade. **Próximo:** 0.4 (completar `templates/resume_template.tex.j2`; hoje o arquivo só tem o preâmbulo, cores e o comando `\entry`).
- **Sessão 4 (Windows — Tarefas 0.4 a 5.2 concluídas; 6.1 parcial):** Implementado o app inteiro. Destaques técnicos para a próxima sessão:
  - **Setup:** `.venv` + `pip install -r requirements.txt` + `python -m playwright install chromium`. Adicionado `tenacity` ao `requirements.txt` (o litellm exige quando `num_retries` é usado). `.gitattributes` normaliza LF. `README.md` com instruções. Rodar: `python -m app.main` → `http://localhost:8000`. Testes: `python -m pytest -q` (35 passam, 1 pulado = compilação PDF sem pdflatex).
  - **Template (0.4):** delimitadores `\VAR{}`/`\BLOCK{}`/`\#{}`; nunca escrever esses delimitadores em comentários do `.tex.j2` (o Jinja interpreta). Para chave `items` de dict use `group['items']` (senão resolve `dict.items`). Filtros: `|url`, `|display_url`, `|latex_join(sep)`; todo `\VAR` é escapado via `finalize`.
  - **Dados (1.x):** status de vaga: `nova → aprovada/descartada → gerada | bloqueada | erro`. Candidatura é criada ao gerar o CV (status `a_enviar`). Chaves de API ficam no SQLite (mascaradas na API; enviar a máscara não sobrescreve).
  - **Scraper (2.x):** Crawl4AI (Chromium) com fallback httpx + conversor HTML→Markdown da stdlib. Dedup por URL normalizada e por SHA-256 do conteúdo normalizado. Busca: heurística de links de vaga (mesmo domínio registrável ou portais conhecidos).
  - **LLM (3.x):** litellm. Gemini com rate limit de 4s; fallback para Ollama se a chave faltar ou a chamada falhar (checagem rápida de 3s do Ollama antes de chamar). Claude Sonnet 5.5 **sem `temperature`** (a API rejeita valores não-padrão), `max_tokens=16000`. Respostas validadas por Pydantic com 1 tentativa de reparo do JSON. Guardrail: skills ∈ inventário; id/empresa/cargo/período/nome/repo idênticos ao mestre (normalizando traços/caixa/acentos); bullets e resumo sem tecnologias de `TECH_TERMS` ausentes no mestre, sem números/métricas novos, sem exigências da vaga que o candidato não tem e sem o nome da empresa da vaga nos bullets. Reprovado → retry com feedback (até 2x) → status `bloqueada`, sem PDF.
  - **Renderer (4.1):** gera `outputs/job_<id>_<slug>/curriculo.tex`, `curriculo.pdf` e `diff_report.md`. **A compilação real com pdflatex ainda não foi validada** (este PC não tem TeX). Na próxima máquina com TeX: `python -m pytest -q tests/test_renderer.py` (o teste `test_render_resume_compiles_pdf` deixa de ser pulado).
  - **Testado na UI (navegador):** as 4 abas renderizam sem erros de console; colar vaga → triagem sem chaves mostra erro claro; validação ao vivo do currículo mestre e Kanban OK.
  - **Próximo (6.1 real):** configurar chaves Gemini + Anthropic, instalar pdflatex, rodar uma varredura com 2 vagas reais (1 aderente, 1 não) e conferir PDF + diff. Os commits desta sessão são só locais: falta `git push`.
- **Sessão 5 (Windows — Currículo por pessoa):** O app não traz mais o currículo de ninguém. `data/master_resume.json` foi para o `.gitignore` e removido do histórico local ainda não enviado (`git filter-branch` em `origin/main..main`). O repositório tem só o modelo fictício `data/master_resume.example.json`. A Seção 3 do `PROJECT_SPEC.md` agora descreve o schema em vez de trazer dados pessoais. Caminho configurável por `MASTER_RESUME_PATH` (`config.master_resume_path()`). API: `GET /api/master-resume` → 404 `{missing: true}` quando não cadastrado; `GET /api/master-resume/example`; `PUT` recusa salvar o modelo fictício sem alteração; `/api/health` informa `master_resume.exists`; a varredura pula a triagem (vagas ficam "Nova") enquanto não houver currículo. UI: aviso "Primeiro passo", cartão de boas-vindas e botões Importar/Exportar JSON. Testes usam sempre uma cópia temporária do modelo fictício (37 testes; 1 pulado sem pdflatex). **Atenção:** o "frist commit" já publicado no GitHub contém o `PROJECT_SPEC.md` antigo com telefone/e-mail; limpar exige reescrever o histórico remoto (force push) ou recriar o repositório.
- **Sessão 6 (Windows — PDF validado):** MiKTeX instalado; a primeira compilação real revelou que três quebras de linha `\` do template tinham ficado com uma barra só (`\[4pt]` abria modo matemático e quebrava em `\end{center}`). Corrigido no `resume_template.tex.j2` + asserções de regressão em `tests/test_renderer.py`. Agora 37 testes passam **sem nenhum pulado** (inclui compilação PDF e E2E gerando PDF). Dica Windows: depois de instalar o MiKTeX, abra um terminal novo (ou reinicie o app que hospeda o terminal) para o PATH ser recarregado; em MiKTeX Console marque "instalar pacotes faltantes: Always".

