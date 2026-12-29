# AI Portfolio — Lander Iglesias

Production-ready AI agents built to demonstrate real-world AI engineering skills. Each project is tested and documented.

**Portfolio:** [notion.so/Lander-Iglesias-ed9bca668ca08368ab0c81aed0869e1d](https://www.notion.so/Lander-Iglesias-ed9bca668ca08368ab0c81aed0869e1d)  
**LinkedIn:** [linkedin.com/in/lander-iglesias-aldecoa-](https://www.linkedin.com/in/lander-iglesias-aldecoa-/)  
**Email:** landeriglesiasaldecoa@gmail.com

---

## Agents

### 1. AI WhatsApp Agent for Clinics
Conversational AI agent that handles patient inquiries on WhatsApp, collects structured information (name, treatment, urgency) and escalates automatically to a human agent when needed.

**Tech:** Python · FastAPI · Twilio · OpenAI · RAG · ChromaDB  
**[View project →](backend/agents/dental_agent/)**

---

### 2. AI Lead Capture SaaS Platform
Multi-tenant SaaS platform that deploys custom AI agents on any website with a single `<script>` tag. Features streaming responses (SSE), LLM observability via Langfuse. It was deployed on AWS EC2 until the free tier ended (October 2026) and on Azure App Service until the free credit ran out.

**Tech:** Python · FastAPI · Claude Haiku · SQLite · Resend · Langfuse · Streaming SSE · AWS EC2 · Azure App Service  
**[View project →](backend/agents/lead_capture_agent/)**

---

### 3. RAG PDF Chat Agent
Conversational agent that answers questions about PDF documents using Retrieval-Augmented Generation. Supports conversation history, expandable cited sources, and a compare mode to query two PDFs simultaneously.

**Tech:** Python · FastAPI · LangChain · Claude Haiku · OpenAI Embeddings · ChromaDB  
**[View project →](backend/agents/rag_pdf_agent/)**

---

### 4. PDF Translator — LangGraph Multi-Agent Pipeline
Translates PDFs to any language while preserving the original layout exactly. Uses a 5-node LangGraph pipeline with a quality gate that verifies translations before reconstructing the document. Handles both native text PDFs and image-based PDFs via pixel-level patching.

**Tech:** Python · LangGraph · PyMuPDF · Pillow · Claude Haiku · Claude Sonnet Vision · FastAPI  
**[View project →](backend/agents/pdf_translator_v2/)**

---

### 5. BI Agent — Multi-Agent Analytics
Natural language analytics for any CSV dataset. A 7-node LangGraph pipeline with SQL and Pandas specialists, a quality gate with automatic retry, statistical anomaly detection interpreted by Claude, and automatic chart generation.

**Tech:** Python · LangGraph · Claude Haiku · Pandas · SQLite · Matplotlib · FastAPI  
**[View project →](backend/agents/bi_agent/)**

---

### 6. Document Intelligence Agent
Production-grade document Q&A system. Upload PDFs, ask questions in natural language, get answers with exact citations. Compare mode sends the same question to all indexed documents simultaneously. Fully containerized with Docker.

**Tech:** Python · Docker · docker-compose · PostgreSQL + pgvector · Cloudflare R2 · OpenAI Embeddings · Claude Haiku · FastAPI  
**[View project →](backend/agents/doc_intel_agent/)**

---

### 7. Job Matcher Agent
Hybrid ML + LLM system that scores the fit between a CV and a job offer. Claude labels 500 synthetic training pairs, a GradientBoostingRegressor learns the scoring pattern, and Claude generates a qualitative gap report. Accepts PDF/DOCX/URL input.

**Tech:** Python · scikit-learn · GradientBoostingRegressor · Claude Haiku · PyMuPDF · python-docx · httpx · BeautifulSoup · FastAPI  
**[View project →](backend/agents/job_matcher_agent/)**

---

### 8. Technical Debt Analyzer
Analyzes public GitHub repositories (Python and JS/TS) and returns a 0-100 score with findings in eight families, each citing `file:line`: secrets (including git history), SAST, dependency CVEs, error handling, monoliths and duplication, debug leftovers, ghost tests, and AI-written code tells. Mature scanners run in parallel; Claude reads the riskiest files for design issues. Hardened as a public endpoint: never executes the analyzed code, with size caps, daily quota, monthly budget and a 24 h result cache.

**Demo:** [youtu.be/O_nH_DIkxyU](https://youtu.be/O_nH_DIkxyU)  
**Tech:** Python · LangGraph · gitleaks · semgrep · osv-scanner · ruff · lizard · Claude Sonnet (tool use) · SQLite · Streaming SSE · FastAPI  
**[View project →](backend/agents/tech_debt_agent/)**

---

### 9. Meeting Intelligence Agent
Converts meeting recordings or transcripts into structured intelligence. Transcribes audio with faster-whisper, extracts decisions, action items (with owner + deadline + priority), open questions and pending topics using Claude, indexes everything in PostgreSQL with pgvector, and lets you ask natural language questions about the meeting via RAG.

**Demo:** [youtu.be/s3G7wC6YMX4](https://youtu.be/s3G7wC6YMX4)  
**Tech:** Python · LangGraph · faster-whisper · pydub · Claude Haiku · OpenAI Embeddings · PostgreSQL + pgvector · Streaming SSE · FastAPI  
**[View project →](backend/agents/meeting_intel_agent/)**

---

### 10. MCP Agent — Portfolio MCP Server
An MCP (Model Context Protocol) server that exposes the tools of the Meeting Intelligence Agent to Claude Desktop. Claude can autonomously list meetings, retrieve decisions and action items, search transcripts with semantic similarity, and answer natural language questions via RAG — all directly from a conversation, without touching any UI.

**Tech:** Python · MCP SDK · asyncio · PostgreSQL + pgvector · Claude Haiku  
**[View project →](backend/agents/mcp_agent/)**

---

### 11. Expense Tracker — Personal PWA
Personal expense tracker installable on iPhone as a PWA. Ingests expenses from three unreliable sources — an Apple Shortcuts Wallet automation, bank notification emails, and PayPal emails — parsed and categorized automatically, plus a manual-entry safety net for when the Wallet trigger silently fails (a documented, unresolved Apple bug). Deduplicates the same real purchase when it's reported by both Wallet and the bank email.

**Tech:** Python · FastAPI · PostgreSQL · SQLAlchemy · Claude Haiku · Vanilla JS PWA (manifest + service worker)  
**[View project →](backend/agents/expense_tracker/)**

---

### 12. Taller Mecánico — Multi-Agent Supervisor for a Repair Shop
Simulates a mechanic shop's diagnosis-to-invoice workflow with a supervisor/router pattern across 4 real agents (Router, Diagnóstico, Presupuestador, Evaluador). No agent that produces customer-facing content self-approves: a dedicated Evaluador reviews every diagnosis and every budget through a 3-way verdict — `aprobado`, `rechazado` (with mandatory retry feedback), or `escalado_humano` — never a simple binary pass/fail. Every decision is written to an auditable `decision_log`, traced end-to-end in Langfuse, with customer PII (Fernet + HMAC-SHA256) encrypted at rest. 300+ tests.

**Tech:** Python · Claude Haiku · SQLite · Langfuse · Fernet/HMAC-SHA256 · FastAPI  
**[View project →](backend/agents/taller_mecanico/)**

---

### 13. Handbook RAG — Evaluated RAG with Role-Based Access
Question answering over GitLab's public handbook (4,616 Markdown files, 57,571 chunks). It answers with citations or refuses, using a local `gpt-oss:20b`, and each of five simulated roles only sees the folders it is allowed to. The role filter runs inside the SQL query, and leak tests cover it from search to cache and HTTP. Retrieval and answers were each evaluated on test questions frozen beforehand, and the negative results are published too.

| Configuration | Hit@8 (n = 60) | MRR@10 (n = 60) | Correct answers (n = 60) | Correct refusals (n = 20) |
|---|---|---|---|---|
| C0: fixed windows, semantic search | **0.95** | 0.71 | 0.63 | 0.95 |
| **C3: sections, hybrid search (used by the app)** | 0.92 | 0.72 | **0.85** | **1.00** |
| C5: C3 + reranker | 0.93 | **0.86** | 0.82 | 0.95 |
| C6: C5 + question splitting | 0.92 | 0.82 | 0.80 | 0.95 |

*Partial answers count as 0 in "Correct answers". The split between correct, partial and incorrect is in the project README.*

C3 beats C0 on correct answers (+0.22, 95% CI +0.10 to +0.33). The reranker improves ranking, but neither it nor question splitting shows a measurable gain in answers. Answers come from a single run, graded blind by Claude with a partial author review. All 17 retrieval configurations, confidence intervals and limitations are in the [project README](backend/agents/handbook_rag/README_handbook_rag.md).

**Status:** phases 1, 2, 3a and 3b are complete. It runs locally with an API and a web page, over an index pinned to one handbook commit. Incremental sync (phase 4) is designed but not implemented. The public demo (phase 5) is next.  
**Tech:** Python · FastAPI · PostgreSQL + pgvector · OpenAI Embeddings · Ollama (`gpt-oss:20b`) · bge-reranker-v2-m3 · Vanilla JS  
**[View project →](backend/agents/handbook_rag/)**

---

## Stack

### AI & LLMs
| Tool | Used for |
|---|---|
| Claude Haiku (Anthropic) | Conversational agents, translation, lead capture, analytics, gap reports, meeting extraction, MCP RAG |
| Claude Sonnet Vision (Anthropic) | PDF image analysis, text detection in images |
| OpenAI Embeddings (`text-embedding-3-small`) | RAG vector search, document indexing, meeting indexing |
| LangChain + LCEL | RAG pipeline orchestration |
| LangGraph | Multi-agent pipelines with conditional edges and retry loops |
| Langfuse | LLM observability — traces, token tracking, conversation metadata |
| scikit-learn | GradientBoosting, RandomForest, LinearRegression — Job Matcher Agent |
| faster-whisper | Audio transcription — Meeting Intelligence Agent |
| MCP SDK | Model Context Protocol server — MCP Agent |
| Ollama (`gpt-oss:20b`) | Local answer generation — Handbook RAG |
| bge-reranker-v2-m3 | Reranking in the retrieval evaluation — Handbook RAG |

### Backend
| Tool | Used for |
|---|---|
| Python 3.12 | All agents |
| FastAPI | REST API for all agents |
| Streaming SSE | Progressive streaming responses (Lead Capture, Tech Debt, Meeting Intel) |
| Pydantic | Data validation and schemas |
| PyMuPDF | PDF parsing, text extraction, PDF reconstruction |
| Pillow | Pixel-level image manipulation |
| pypdf | PDF text extraction for RAG |
| python-docx | DOCX extraction — Job Matcher Agent |
| httpx + BeautifulSoup | URL scraping — Job Matcher Agent |
| SQLAlchemy | ORM for PostgreSQL |
| boto3 | S3-compatible storage client (Cloudflare R2) |
| Twilio | WhatsApp messaging |
| Resend | Transactional email delivery |
| gitleaks, semgrep, osv-scanner | Secrets, SAST and CVE scanning — Tech Debt Analyzer |
| ruff, lizard | Python lint, complexity and duplication — Tech Debt Analyzer |
| pydub | Audio preprocessing — Meeting Intelligence Agent |

### Data & Storage
| Tool | Used for |
|---|---|
| PostgreSQL + pgvector | Production vector store — Document Intelligence + Meeting Intelligence + MCP Agent + Handbook RAG |
| ChromaDB | Vector store for RAG agents |
| SQLite | Session state, leads, events, tenants |
| Pandas + NumPy | Data analysis — BI Agent |
| Matplotlib | Chart generation — BI Agent |

### Infrastructure & Cloud
| Tool | Used for |
|---|---|
| Docker + docker-compose | Containerization — Document Intelligence Agent |
| AWS EC2 | Cloud deployment — t3.micro (eu-west-1); taken down when the free tier ended |
| AWS IAM | User management and access control |
| AWS ECR | Container registry |
| Azure App Service | PaaS deployment — Lead Capture Agent (B1, West Europe); taken down when the free credit ran out |
| Azure Container Registry (ACR) | Private Docker image registry |
| Cloudflare R2 | S3-compatible persistent PDF storage |
| Render | Production deployment for non-containerized agents |

### Dev & Quality
| Tool | Used for |
|---|---|
| pytest | Unit and integration tests |
| GitHub Actions | Runs the test suite on every push and pull request |
| Ruff + Black | Linting and formatting |
| gitleaks | Secret scanning in pre-commit hooks |
| pre-commit | Automated code quality checks |
| python-dotenv | Environment variable management |

---

## Repository structure

```
backend/
├── main.py                      # FastAPI app entrypoint
└── agents/
    ├── dental_agent/            # WhatsApp agent for clinics
    ├── lead_capture_agent/      # Multi-tenant lead capture SaaS + Langfuse + SSE
    ├── rag_pdf_agent/           # RAG PDF chat agent
    ├── pdf_translator_v2/       # LangGraph PDF translation pipeline
    ├── bi_agent/                # Multi-agent BI analytics (LangGraph)
    ├── doc_intel_agent/         # Document intelligence (Docker + PostgreSQL)
    ├── job_matcher_agent/       # ML + LLM CV/job fit scorer
    ├── tech_debt_agent/         # GitHub repo debt analyzer (scanners + Claude)
    ├── meeting_intel_agent/     # Meeting analyzer (Whisper + Claude + pgvector)
    ├── mcp_agent/               # MCP server — Claude Desktop integration
    ├── mcp_demo/                # MCP demo server (development)
    ├── handbook_rag/            # Evaluated RAG with role-based access (pgvector + Ollama)
    └── expense_tracker/         # Personal expense PWA (Docker + PostgreSQL)
ml_intro/                        # Classical ML fundamentals (sklearn)
tests/
scripts/
docker-compose.yml
Dockerfile
```

---

## Running locally

```bash
git clone https://github.com/LanderIglesias/LanderWorks-Agents.git
cd LanderWorks-Agents
pip install -r requirements.txt
cp .env.example .env  # Add your API keys
uvicorn backend.main:app --reload --port 8000
```

For the Document Intelligence Agent (requires Docker):

```bash
docker-compose up --build
# Demo available at http://localhost:8001/doc-intel/demo
```

For the Meeting Intelligence Agent (requires Docker for PostgreSQL):

```bash
docker run -d --name meeting_intel_db \
  -e POSTGRES_USER=your_user -e POSTGRES_PASSWORD=your_pass \
  -e POSTGRES_DB=meeting_intel -p 5433:5432 \
  pgvector/pgvector:pg16
# Demo available at http://localhost:8000/meeting-intel/demo
```

For the Expense Tracker (requires Docker for PostgreSQL):

```bash
docker-compose up db_expense_tracker --build
# Demo available at http://localhost:8000/expense-tracker/demo
```

For Handbook RAG (requires Docker, Ollama and a one-time index), follow its [README](backend/agents/handbook_rag/README_handbook_rag.md).

For the MCP Agent (Claude Desktop integration):

Add to `%APPDATA%\Claude\claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "portfolio-mcp": {
      "command": "path/to/.venv/Scripts/python.exe",
      "args": ["path/to/backend/agents/mcp_agent/server.py"],
      "cwd": "path/to/AI-Portfolio"
    }
  }
}
```

Para desarrollo local: tras clonar el repo, ejecuta 
`npx impeccable install --providers=claude,github --scope=project --force` 
y luego `/impeccable init` dentro de Claude Code, para reinstalar la skill 
de diseño (no está versionada en el repo, se trata como dependencia).

---

## Environment variables

| Variable | Required for |
|---|---|
| `ANTHROPIC_API_KEY` | All Claude-powered agents |
| `OPENAI_API_KEY` | RAG agents (embeddings) · Dental agent · Meeting Intel |
| `HANDBOOK_DATABASE_URL` | Handbook RAG (PostgreSQL, port 5437) |
| `LANGFUSE_PUBLIC_KEY` | Lead capture agent + Taller Mecánico (LLM observability) |
| `LANGFUSE_SECRET_KEY` | Lead capture agent + Taller Mecánico (LLM observability) |
| `ADMIN_TOKEN` | Lead capture agent admin panel |
| `RESEND_API_KEY` | Lead capture agent email delivery |
| `TWILIO_ACCOUNT_SID` | WhatsApp agent |
| `TWILIO_AUTH_TOKEN` | WhatsApp agent |
| `DATABASE_URL` | Document Intelligence Agent (PostgreSQL) |
| `MEETING_DATABASE_URL` | Meeting Intelligence Agent + MCP Agent (PostgreSQL port 5433) |
| `R2_ACCESS_KEY_ID` | Document Intelligence Agent (Cloudflare R2) |
| `R2_SECRET_ACCESS_KEY` | Document Intelligence Agent (Cloudflare R2) |
| `R2_ENDPOINT_URL` | Document Intelligence Agent (Cloudflare R2) |
| `R2_BUCKET_NAME` | Document Intelligence Agent (Cloudflare R2) |
| `WHISPER_MODEL_SIZE` | Meeting Intelligence Agent (default: base) |
| `WHISPER_DEVICE` | Meeting Intelligence Agent (default: cpu) |
| `EXPENSE_TRACKER_DATABASE_URL` | Expense Tracker (PostgreSQL, port 5434) |
| `EXPENSE_TRACKER_POSTGRES_DB` | Expense Tracker (docker-compose db init) |
| `EXPENSE_TRACKER_POSTGRES_USER` | Expense Tracker (docker-compose db init) |
| `EXPENSE_TRACKER_POSTGRES_PASSWORD` | Expense Tracker (docker-compose db init) |