# Backlog & Controle de Progresso — AutoResume & Job Matcher

> **Instrução para o Agente:** Este arquivo é a fonte de verdade sobre o andamento do projeto. Mantenha-o atualizado a cada entrega para permitir a troca contínua entre computadores (Linux / Windows).
> **Legenda:** `[ ]` Pendente | `[~]` Em andamento | `[x]` Concluído | `[!]` Bloqueado

---

## Épico 0: Setup, Portabilidade Multi-PC e Dados Base
- [ ] **0.1. Estrutura e Portabilidade SO:** Criar árvore de diretórios (`app/`, `templates/`, `data/`, `outputs/`), `.gitignore` (ignorando `.env`, `data/*.db`, `outputs/*.pdf`, `__pycache__`, `.venv/`) e `.env.example`. Garantir que todos os caminhos usem `pathlib.Path` (compatível com Linux e Windows).
- [ ] **0.2. Requisitos e Dependências:** Gerar `requirements.txt` (`fastapi`, `uvicorn`, `pydantic`, `litellm`, `crawl4ai`, `playwright`, `jinja2`, `python-dotenv`, `httpx`).
- [ ] **0.3. Fonte da Verdade (`data/master_resume.json`):** Salvar o JSON completo do Currículo Mestre conforme definido na Seção 3 do `PROJECT_SPEC.md`.
- [ ] **0.4. Template LaTeX (`templates/resume_template.tex.j2`):** Criar o template Jinja2 com delimitadores seguros (`\VAR{}` e `\BLOCK{}`) preservando a identidade visual (`#007D80`).

## Épico 1: Camada de Dados e Schemas (Pydantic + SQLite)
- [ ] **1.1. Schemas Pydantic (`app/schemas.py`):** Definir `JobPosting`, `MatchAnalysis`, `TailoredResume`, `AuditResult`, `LLMSettings` e `ApplicationUpdate`.
- [ ] **1.2. Banco de Dados SQLite (`app/database.py`):** Criar inicialização automática das tabelas `jobs`, `applications` e `settings` (persistindo chaves de API, modelo de triagem, modelo de reescrita e score mínimo de corte), com operações CRUD limpas.

## Épico 2: Coleta de Vagas (Scraping Limpo & Deduplicação)
- [ ] **2.1. Extrator de Conteúdo (`app/scraper.py`):** Implementar coleta via `Crawl4AI` / `Playwright` convertendo páginas de vagas em Markdown limpo (sem HTML bruto) e gerando hash SHA-256 para evitar reprocessamento de vagas duplicadas no SQLite.
- [ ] **2.2. Suporte a Lote e Fontes:** Permitir ingestão via lista de URLs diretas ou URLs de busca configuradas na interface.

## Épico 3: Pipeline de IA Híbrido & Guardrail Anti-Alucinação
- [ ] **3.1. Estágio A — Triagem Custo Zero (`app/llm_pipeline.py`):** Integrar `litellm` usando `gemini/gemini-2.5-flash` (Google AI Studio Free Tier, com *rate limit* seguro) e *fallback* automático para `ollama/qwen2.5:7b` caso ocorra erro de cota ou ausência de chave. Extrair `JobPosting` e calcular `MatchAnalysis` (score 0–100%).
- [ ] **3.2. Estágio B — Reescrita Cirúrgica (`app/llm_pipeline.py`):** Para vagas com score `>= min_score`, acionar `anthropic/claude-sonnet-5-5` com System Prompt estrito para gerar `TailoredResume` + `diff_report`.
- [ ] **3.3. Validador Determinístico (`verify_no_hallucinations`):** Implementar auditoria em Python que cruza todas as *hard skills*, empresas, cargos e datas gerados contra `data/master_resume.json`. Bloquear PDF e disparar retry automático (até 2x) caso detecte termo inventado.

## Épico 4: Motor de Renderização PDF (LaTeX + Diff)
- [ ] **4.1. Sanitização e Compilação (`app/renderer.py`):** Implementar função de escape de caracteres especiais do LaTeX (`&`, `%`, `$`, `#`, `_`, `{`, `}`), renderizar `resume_template.tex.j2`, compilar via `pdflatex` (tratando ausência do TeX Live/MiKTeX com mensagem clara na UI) e salvar `diff_report.md` + PDF em `outputs/`.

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