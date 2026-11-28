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

```json
{
  "personal_info": {
    "name": "GUILHERME EMETÉRIO",
    "location": "Petrolina, PE",
    "phone": "(00) 00000-0000",
    "email": "email@example.com",
    "linkedin": "[https://www.linkedin.com/in/guilherme-emeterio-developer](https://www.linkedin.com/in/guilherme-emeterio-developer)",
    "github": "[https://github.com/DankAlighieri](https://github.com/DankAlighieri)",
    "languages": [
      {
        "language": "Inglês",
        "proficiency": "Proficiente (leitura e compreensão de documentação técnica; comunicação oral em conversas)"
      }
    ]
  },
  "education": [
    {
      "degree": "Bacharelado em Engenharia de Computação",
      "institution": "Universidade Federal do Vale do São Francisco — UNIVASF",
      "period": "Fev/2024 – Dez/2028 (previsão)"
    },
    {
      "degree": "Técnico Integrado em Química",
      "institution": "Instituto Federal do Sertão Pernambucano",
      "period": "2016 – 2019"
    }
  ],
  "complementary_education": [
    "Fundamentos em IoT e Edge AI",
    "Introdução a Sistemas Embarcados",
    "Academia HackTown",
    "Algoritmos e Programação Orientada a Objetos com Swift"
  ],
  "skills_inventory": {
    "languages": ["Python", "C", "C++", "Java", "Go", "TypeScript", "JavaScript", "SQL", "MicroPython"],
    "frontend": ["React", "Next.js", "Vite", "Tailwind CSS", "JavaFX"],
    "backend_and_apis": ["Spring", "Spring Security", "Wails", "APIs REST", "Autenticação e Controle de Acesso", "Validação de Dados", "Integração de Serviços"],
    "ai_and_computer_vision": ["Visão Computacional", "Classificação de Imagens", "Construção e Rotulação de Datasets", "Roboflow", "TensorFlow", "Keras", "TensorFlow Lite", "scikit-learn", "NumPy", "Random Forest", "Kaggle", "Edge AI"],
    "embedded_and_electronics": ["ESP32", "FreeRTOS", "Firmware em C", "Aquisição e Processamento de Sinais de Sensores", "Telemetria", "LoRa", "KiCad", "Simulação no Wokwi", "Eletrônica", "Automação Industrial"],
    "databases": ["PostgreSQL", "MySQL", "Modelagem Relacional"],
    "devops_and_tools": ["Linux", "Git", "GitHub", "Maven", "Cisco Packet Tracer", "Redes de Computadores", "VLANs", "Roteamento"],
    "software_engineering": ["Testes Unitários", "Testes de Integração", "UML", "Scrum", "Gestão de Backlog", "Levantamento de Requisitos", "Desenvolvimento Assistido por IA"]
  },
  "experiences": [
    {
      "id": "exp_neurotriagem",
      "organization": "NeuroTriagemAI",
      "role": "Product Owner | Machine Learning e Sistemas Embarcados",
      "period": "Jul/2026 – Atual",
      "domains": ["IA", "Visão Computacional", "Embarcados", "Produto"],
      "bullets": [
        "Desenvolvimento de solução de triagem neurológica assistida por Inteligência Artificial, integrando dados fisiológicos, sistemas embarcados e modelos de classificação.",
        "Treinamento de modelos de Machine Learning com datasets públicos do Kaggle, incluindo preparação, organização e processamento de dados para classificação.",
        "Integração de dados fisiológicos com modelo baseado em Random Forest para geração de métricas de apoio à triagem.",
        "Desenvolvimento de pipeline de Visão Computacional, envolvendo construção de dataset, rotulação no Roboflow e treinamento de modelos.",
        "Desenvolvimento de firmware para aquisição e processamento de sinais fisiológicos, integrando sensores, hardware e software.",
        "Atuação como Product Owner, com levantamento de requisitos, definição de funcionalidades, gestão de backlog e modelagem UML."
      ]
    },
    {
      "id": "exp_cactus",
      "organization": "Cactus Rocket Design",
      "role": "Membro de Eletrônica e Aviônica",
      "period": "Maio/2026 – Atual",
      "domains": ["Embarcados", "Eletrônica"],
      "bullets": [
        "Desenvolvimento e refatoração de firmware em C, implementando funcionalidades de aquisição e processamento de dados de sensores.",
        "Participação no desenvolvimento de sistema de telemetria, com transmissão e visualização de dados operacionais.",
        "Integração de componentes eletrônicos e software embarcado, com foco em confiabilidade."
      ]
    },
    {
      "id": "exp_pnaat",
      "organization": "Residência PNAAT — Programa Nacional de Formação em Sistemas Embarcados",
      "role": "Residente — Visão Computacional, IoT e Sistemas Embarcados",
      "period": "2026",
      "domains": ["IA", "Visão Computacional", "Embarcados"],
      "bullets": [
        "Treinamento e avaliação de modelos de classificação e visão computacional.",
        "Formação prática em Sistemas Embarcados, Internet das Coisas (IoT), Edge AI e Automação Industrial."
      ]
    },
    {
      "id": "exp_scasys",
      "organization": "Scasys",
      "role": "Desenvolvedor Full Stack Voluntário",
      "period": "Ago/2025 – Atual",
      "domains": ["Full Stack", "Backend", "Software"],
      "bullets": [
        "Desenvolvimento de aplicação para cálculos de química verde utilizando Go e Wails, participando da arquitetura back-end, modelagem de dados e definição de rotas.",
        "Implementação de testes unitários e de integração, contribuindo para confiabilidade e manutenção do software.",
        "Utilização de Inteligência Artificial no desenvolvimento back-end, apoiando implementação, análise de código, identificação de problemas e refatoração com revisão e testes."
      ]
    },
    {
      "id": "exp_inovejr",
      "organization": "Inove Jr. — Empresa Júnior de Engenharia da Computação",
      "role": "Desenvolvedor Backend",
      "period": "Mar/2024 – Set/2025",
      "domains": ["Backend", "Full Stack", "Software"],
      "bullets": [
        "Desenvolvimento back-end com TypeScript, Next.js e PostgreSQL, incluindo integração de APIs, validação de dados e persistência relacional.",
        "Participação no levantamento de requisitos, desenvolvimento colaborativo e versionamento de código com Git/GitHub."
      ]
    },
    {
      "id": "exp_freelance",
      "organization": "Desenvolvedor Front-end Freelance",
      "role": "Desenvolvedor Web (React e TypeScript)",
      "period": "2025 – 2026",
      "domains": ["Frontend", "Full Stack"],
      "bullets": [
        "Desenvolvimento de landing pages com React, TypeScript, Vite e Tailwind CSS, incluindo projetos para a clínica Amavi e a tutoria de redação Jô Santos.",
        "Aplicação de técnicas de desenvolvimento assistido por IA para prototipação, implementação, refatoração e depuração de código."
      ]
    }
  ],
  "projects": [
    {
      "id": "proj_mnist",
      "name": "Classificação de Dígitos Manuscritos",
      "subtitle": "Python | Machine Learning | TensorFlow Lite",
      "period": "Jul/2026",
      "repo": "[https://github.com/DankAlighieri/processoseletivoIA](https://github.com/DankAlighieri/processoseletivoIA)",
      "domains": ["IA", "Visão Computacional", "Edge AI"],
      "bullets": [
        "Rede neural convolucional com TensorFlow/Keras no dataset MNIST, alcançando 99,16% de acurácia no conjunto de teste com uso de NumPy e scikit-learn.",
        "Conversão do modelo para TensorFlow Lite, reduzindo o tamanho do arquivo em cerca de 91,6%."
      ]
    },
    {
      "id": "proj_contador_iot",
      "name": "Contador de Produção Não-Intrusivo",
      "subtitle": "ESP32 | MicroPython | Simulação no Wokwi",
      "period": "Jul/2026",
      "repo": "[https://github.com/DankAlighieri/processoseletivoIoT](https://github.com/DankAlighieri/processoseletivoIoT)",
      "domains": ["Embarcados", "IoT"],
      "bullets": [
        "Sistema de contagem de peças com sensor LDR, detecção de microparadas, temporização não bloqueante e debounce por software."
      ]
    },
    {
      "id": "proj_condomanager",
      "name": "CondoManager — Sistema de Gestão de Condomínio",
      "subtitle": "Java 17 | JavaFX | MySQL | Maven",
      "period": "Em andamento",
      "repo": "[https://github.com/DankAlighieri/CondoManager](https://github.com/DankAlighieri/CondoManager)",
      "domains": ["Software", "Backend"],
      "bullets": [
        "Desenvolvimento de sistema de gestão condominial com Java 17, JavaFX e MySQL, incluindo regras de negócio e persistência relacional.",
        "Levantamento de requisitos, organização de backlog e modelagem UML de estados, atividades e sequência."
      ]
    },
    {
      "id": "proj_turisguide",
      "name": "TurisGuide",
      "subtitle": "Java | Spring | Spring Security | PostgreSQL | APIs REST",
      "period": "Fev/2025 – Jun/2025",
      "repo": "[https://github.com/DankAlighieri/TurisGuide](https://github.com/DankAlighieri/TurisGuide)",
      "domains": ["Backend", "Full Stack"],
      "bullets": [
        "Aplicação web para gerenciamento colaborativo de viagens, implementando APIs REST, autenticação e controle de acesso com Spring Security.",
        "Modelagem de banco relacional em PostgreSQL e atuação como Scrum Master na organização das entregas da equipe."
      ]
    },
    {
      "id": "proj_rtos",
      "name": "Estudos de RTOS no ESP32",
      "subtitle": "Projetos Acadêmicos | FreeRTOS",
      "period": "2026",
      "repo": null,
      "domains": ["Embarcados"],
      "bullets": [
        "Projetos de estudo de sistemas operacionais de tempo real no microcontrolador ESP32 utilizando FreeRTOS."
      ]
    },
    {
      "id": "proj_pcb_lora",
      "name": "Placa com ESP32 e LoRa",
      "subtitle": "KiCad | Hardware",
      "period": "2026",
      "repo": null,
      "domains": ["Embarcados", "Eletrônica"],
      "bullets": [
        "Projeto de placa de circuito impresso desenhada no KiCad integrando ESP32 DevKit V1 e módulo transceptor LoRa E22."
      ]
    },
    {
      "id": "proj_estacionamento",
      "name": "Estacionamento Inteligente",
      "subtitle": "Projeto de Instrumentação Eletrônica",
      "period": "2026",
      "repo": null,
      "domains": ["Embarcados", "Eletrônica"],
      "bullets": [
        "Responsável pelo desenvolvimento e integração dos sensores de detecção das vagas."
      ]
    }
  ]
}