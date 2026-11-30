# M1 session handoff: security and backend reliability

M1 is **not started** and needs explicit authorization. Scope, authorization matrix and test list are in `docs/ROADMAP.md` (M1); this file records what the code does today (verified by reading it at the end of M0).

## Start here
- Read `CLAUDE.md`, `docs/ROADMAP.md` (M1), `docs/milestones/M0.md`.
- Branch from `m0-foundation` (or from `main` once it is merged).

## Findings: failure semantics
| Finding | Where |
|---|---|
| Answer agent catches every exception and returns an ordinary `Answer` ("Unable to generate...") with no citations | `src/agents/answer.py`, `except` blocks of `generate_answer_node` |
| Counter agent does the same with a placeholder `CounterArgument` (`severity="moderate"`) | `src/agents/counter.py` |
| Both set `state["error"]`, but **nothing reads it** | no reader in `src/` |
| Zero citations gives `all_citations_valid=True`, so the gate can answer: error text and "the clauses contain nothing" both come back `success: true` | `src/agents/verifier.py`, `src/graph/decision_gate.py` |
| Retrieval exceptions become an empty result, indistinguishable from "nothing relevant" | `src/agents/retriever.py` |
| Any pipeline exception is reported as `RefusalReason.OUT_OF_SCOPE` with `str(e)` in the explanation and verification issues | `src/graph/state_machine.py:run_legal_rag_query` |
| `RefusalReason` has no value for retrieval, provider, configuration or internal failure | `src/schemas/response.py` |
| Frontend knows only `success && answer` versus refusal (plus a thrown HTTP error) | `frontend/app/query/page.tsx`, `frontend/lib/api.ts` |

## Findings: logging and error exposure
- `setup_logger()` is **never called by the app**, so loguru's default sink is active: DEBUG level, `backtrace` and `diagnose` on (prints local variable values). `LOG_LEVEL` is ignored. `setup_logger` itself also sets `diagnose=True`.
- Content in log lines: query text (`api/routes/query.py`, `graph/state_machine.py`), raw model output (`utils/llm_client.py`), quotes and clause text (`agents/verifier.py` warnings), counter-argument contents (`agents/counter.py`).
- Six places return `str(e)` to the client.

## Findings: retries, latency, tokens
- The `tenacity` decorator retries only builtin `TimeoutError`/`ConnectionError`; Groq SDK exceptions are not subclasses, so it likely never fires (**confirm with a test**).
- `ChatGroq` has its own `max_retries=2` with backoff, invisible to application logs. No explicit request timeout is set.
- Observed: first queries 3-6 s, later ones often 20-45 s. Rate limiting is a hypothesis only; no 429 has been observed in logs.
- `usage_metadata` provides input and output tokens; reasoning tokens came back empty/0 in M0 probes, so verify what the provider exposes.
- Cost estimation in `llm_client.py` matches old model names; it needs a configurable price table.
- `LLMClient.generate` mutates `llm.max_tokens` on a shared client instance.

## Findings: structured output
- Today: prompt-requested JSON, parsed and repaired by hand (`utils/llm_client.py`), including a silent default for a missing `severity`.
- Pinned `langchain-groq==0.3.8` offers `with_structured_output(method="json_schema")` but **discards `strict`**. Strict mode needs the `groq` SDK directly or a newer `langchain-groq`; also check model support and which Pydantic constructs the strict subset rejects.
- At default reasoning effort `gpt-oss-20b` hit the counter agent's 1500-token limit in 4/12 runs; `low` gave 0/12. Keep `low` unless M4 shows otherwise.

## Findings: security (unchanged from the audit)
Path traversal on upload; no size/type limits; temp files leaked on error; no authentication, ownership or rate limits; no query length cap; partial prompt-injection fencing; service-role key for Storage; RLS enabled but without per-user policies, and the app connects as the table owner (bypasses RLS).

## Check before M1 coding
- Whether any earlier deployment of this app is still publicly reachable. If so it runs the unfixed code: take it down or restrict it.

## Suggested order
1. Logging: configure one sink at startup (no `diagnose`), remove content from log lines, generic error bodies, request ID. Test that sentinel query/document/key strings never appear.
2. Outcome model: explicit status in the response, agents propagate failures, gate and scorer skip scoring on failure, frontend renders each outcome. Tests with a mocked LLM per outcome.
3. Instrumentation (timing, retries, tokens, cost), then measure latency before changing anything.
4. Structured-output evaluation.
5. Auth, ownership, upload hardening, limits, prompt fencing, RLS policies (`004_*.sql`; Supabase needs backup and approval).

## Acceptance criteria
- Every outcome in the roadmap has a distinct, tested status; no failed model call yields `success: true` or a confidence score.
- Evidence-required queries never succeed without citations.
- Sentinel tests prove no query, document text or credential reaches logs or error bodies.
- Per-request timing, retry and token records exist, and a short written latency analysis cites them.
- The M1 security test list in the roadmap passes.
- `docs/milestones/M1.md` and `docs/learning/M1.md` written.

## Verification commands (from `backend/`)
```bash
python -m pytest
ruff check .
python -m scripts.migrate --dry-run
python -m scripts.check_integrity
cd ../frontend && npm run lint && npx tsc --noEmit && npm run build
```
Database tests need the throwaway Postgres in `CLAUDE.md`.
