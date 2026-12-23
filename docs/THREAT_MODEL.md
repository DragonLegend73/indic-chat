# Indic-Chat Threat Model (STRIDE + OWASP LLM Top 10)

## 1. Architecture & Trust Boundaries

```text
[Student / Teacher Browser (React 19 + Vite)]
        │  HTTPS (expected in prod) / REST + SSE
        ▼  [Trust Boundary 1: Public / LAN Client → FastAPI Backend]
[FastAPI API Layer]
  ├─ Auth & RBAC (JWT + bcrypt, teacher-only /analytics, PATCH/DELETE /students)
  ├─ Rate Limiting (slowapi) & HTTP Security Headers Middleware
  ├─ Input Validation (Pydantic bounds, language/subject allowlists)
  ├─ Prompt Sanitization & XML Delimiter Fencing (templates.py, intent.py)
  ├─ SQLite (SQLAlchemy parameterized ORM)
  ├─ ChromaDB (NCERT textbook chunks ingested via offline CLI ingest.py)
  ├─ Local ML Models (IndicLID, IndicTrans2, bge-small-en-v1.5)
        │  [Trust Boundary 2: Backend → External / Local Model Providers]
        ▼
[Ollama (local) | OpenRouter / Groq (external API fallback) | Hugging Face Hub]
```

## 2. STRIDE Analysis & Mitigations

| Category | Threat | Mitigation Implemented | Residual Risk / Next Step |
| --- | --- | --- | --- |
| **Spoofing** | Forged teacher JWT or brute-forced teacher password | `bcrypt.checkpw` against `TEACHER_PASSWORD_HASH` (no default `"admin"`), fail-closed `JWT_SECRET` (≥ 32 chars in non-dev), ephemeral dev secret, `5/minute` login throttle, `sub == "teacher"` check | Add per-student authentication/sessions when moving beyond classroom-kiosk mode |
| **Tampering** | Prompt injection via chat message, quiz topic, or poisoned RAG chunk; quiz score spoofing | Control-token & delimiter neutralization (`sanitize_untrusted_text`), XML-fenced data tags, explicit instruction hierarchy in `SYSTEM_PROMPT`, `<\|think\|>` stripped from untrusted prompts, PDF magic-byte/size/page/symlink validation and sanitized chunk IDs | **Open:** `/api/quiz/evaluate` currently accepts `correct_answer` from the client; move generated questions to server-side DB storage referenced by `quiz_id` |
| **Repudiation** | Silent loss of chat audit logs | Replaced bare `except: pass` in streaming chat persistence with a dedicated `async_session_factory()` session and logged exceptions | Add structured security audit logging for teacher logins, failed auth attempts, and student deletions |
| **Information Disclosure** | Secret leaks, stack/DB errors, OpenAPI exposure, markdown image beacons | Generic `500` handler, `/api/health` strips raw exception strings, `/docs`/`/redoc`/`/openapi.json` disabled outside development, `Cache-Control: no-store` on `/api/auth/` and `/api/analytics/`, `<img>` disallowed in LLM Markdown output, removed debug `console.log` calls | Add PII redaction (DPDP Act 2023) before sending fallback prompts to external cloud APIs (OpenRouter/Groq) |
| **Denial of Service** | Oversized prompts/PDFs, KaTeX macro expansion, unbounded session memory, request floods | `slowapi` rate limits on auth, chat, quiz, and student creation; `max_length` bounds across Pydantic models & `TranslationService.translate`; `ConversationHistory` capped at 500 sessions; `MAX_PDF_BYTES` (50 MB) & `MAX_PDF_PAGES` (500); KaTeX `maxExpand: 1000` | Use Redis-backed rate limiting if deploying multiple workers |
| **Elevation of Privilege** | Unsafe remote code loading, symlink escape during PDF ingestion | `INDICTRANS2_ALLOWED_REPOS` allowlist + pinned Hugging Face commit SHAs (`INDICTRANS2_*_REVISION`); `ingest_directory` enforces resolved path containment inside `pdf_dir` | Run containerized backend as non-root user with read-only filesystem where possible |

## 3. OWASP LLM Top 10 Checklist

* **LLM01 Prompt Injection:** Mitigated via token stripping, XML data delimiters, and system-prompt instruction hierarchy. Follow-up: evaluate cross-lingual (Indic/Hinglish) injection resistance systematically.
* **LLM02 Sensitive Information Disclosure:** External fallback APIs only invoked when primary Ollama fails and API key is configured; logs omit raw upstream bodies/API keys. Follow-up: add Indian PII redaction before external fallback.
* **LLM03 Supply Chain:** Allowlisted IndicTrans2 repos pinned to 40-char Hugging Face commit SHAs; removed redundant unpinned jsDelivr KaTeX stylesheet from `frontend/index.html`; added `gitleaks`, `semgrep`, `bandit`, and `npm audit` CI workflow. **Action required:** `transformers==4.39.3` is pinned for IndicTrans2 compatibility—monitor CVEs and plan an upgrade + `pip-audit` gate.
* **LLM05 Improper Output Handling:** `react-markdown` renders without `rehype-raw` (blocks raw HTML/script execution), disallows `img`/`iframe`/`script`/`object`/`embed`/`form`, enforces `rel="noopener noreferrer nofollow"` on links, and restricts KaTeX (`trust: false`, `maxExpand: 1000`).
* **LLM06 Excessive Agency:** The LLM has no tool-calling or DB-write permissions; it only returns text or JSON quiz questions parsed with `json.loads`.
* **LLM10 Unbounded Consumption:** Input lengths, `ConversationHistory` session count, PDF size/pages, and endpoint request rates are bounded.

## 4. Prioritized Follow-Up Roadmap

1. **Server-side quiz state:** Persist generated quiz questions and `correct_answer` in SQLite; accept only `quiz_id` + `student_answer` on `/api/quiz/evaluate`.
2. **Per-student auth:** Replace open `StudentSelect` access with student login/passcode or teacher-issued session tokens for multi-tenant deployments.
3. **Dependency upgrades & SCA:** Run `pip-audit` once `transformers` / `indictranstoolkit` are upgraded off `4.39.3`, and add a non-root `Dockerfile` / `docker-compose.yml`.
4. **DPDP Act 2023 controls:** Add retention TTLs, consent notices, and PII redaction before external LLM fallback.
5. **Cross-lingual red-teaming:** Evaluate prompt-injection & jailbreak ASR across all supported Indic scripts (especially English-pivot bypasses).
