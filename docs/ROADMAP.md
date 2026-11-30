# VeritasAI roadmap (M0–M8)

## Objective
Evolve VeritasAI into a reproducible, secure and observable multi-agent RAG system, emphasizing backend reliability, evidence-grounded evaluation, containerized deployment and operational engineering practices.

This builds on the existing FastAPI + LangGraph + Next.js code; nothing gets rewritten.

**Status:** M0 complete (see `docs/milestones/M0.md`). M1 not started (see `docs/milestones/M1-handoff.md`). Each milestone gets its own session and a review before it begins.

> **Embedding decision (2026-11-30), supersedes earlier "API-only" text:** default is local FastEmbed `BAAI/bge-small-en-v1.5` (384-dim); OpenAI is optional. Consequences: M2 images keep the model in a persistent cache volume (or bake it in at build); M4 must tune `RETRIEVAL_MIN_SIMILARITY` on the dev set only (BGE scores unrelated text around 0.4–0.5, so 0.25 filters nothing); M6 sizes memory requests per replica from measurements and mounts the cache; M8 needs well over 512 MB RAM (see M0 record) and no embedding API budget.

Status labels: **[impl]** in code · **[tested]** automated tests · **[local]** verified locally / compose / kind · **[public]** live URL.

## Starting point (before M0)
FastAPI + LangGraph pipeline and a Next.js frontend, with an unfinished embedding migration, no committed database schema, print-style test scripts and no pytest suite. The security audit below was taken at that point and is **still open** unless a milestone record says otherwise.

### Security audit findings
| Issue | Where |
|---|---|
| Path traversal (`temp_dir / file.filename`) | `routes/documents.py` upload |
| No size or type limits, whole file in memory, temp file leaked on error | upload |
| No authN/authZ: anyone can upload, list or delete | documents routes |
| No ownership: retrieval searches every document | `retriever.py`, `pgvector_store.py` |
| `detail=str(e)` leaks internals | all routes |
| No rate limit or query cap → unbounded LLM/embedding spend | `/api/query`, upload |
| No explicit timeouts; retries only on Python `TimeoutError`/`ConnectionError` | `utils/llm_client.py` |
| Retrieved text only partly fenced as untrusted | `agents/prompts/*.txt` |
| Service-role key used for all DB access | `utils/supabase_client.py` |
| `pickle.load` of local FAISS chunks (document it, low risk) | `retrieval/vector_store.py` |

---

## Cross-cutting rules (apply to every milestone)
- **Tests ship with the code they cover.** A milestone isn't complete until its own tests pass in `pytest -m "not live"`. Security-sensitive code is never merged without regression tests.
- **Implementation record.** Each finished milestone adds `docs/milestones/Mx.md` with: actual changes, tests executed and their results, verification command output or screenshots, known limitations, and **supported** claims, each one labelled [impl]/[tested]/[local]/[public]. Unbuilt roadmap items are never recorded as capabilities.
- **Learning section.** Each infrastructure/backend milestone ships a `docs/learning/Mx.md`: concepts, commands for you to run yourself with the expected output, common failures, a debugging exercise, trade-offs, and review questions. The outlines are below.
- **No real data in git:** no documents beyond the synthetic `test_data/`, no credentials, no private indexes, no backups. `.gitignore` covers `backups/`, `*.dump`, `vector_store*/`.

---

## M0: Foundation (repo, embeddings, DB access, imports, migrations)
**Objective:** a correct, reproducible, testable base with one DB access path.
**Partially there:** `Settings` (pydantic-settings), the FAISS dim check in `add_chunks`, `ingest_test_docs.py`, the OpenAI embedder, and psycopg2 already used for search.
**Changes:**
1. `CLAUDE.md` (this session).
2. **Import layout:** add `backend/pyproject.toml` (pytest `pythonpath=["."]`, ruff config), use `src.*` imports everywhere, remove the `sys.path` hacks, and move the root demo scripts into `backend/scripts/`. pytest collection must come out clean.
3. **Embeddings:** FastEmbed by default, OpenAI optional; provider, model and dimension validated; `FakeEmbedder` for tests only.
4. **Index metadata + fail-fast:** FAISS `index_meta.json` and a pgvector `index_meta` row (model, dim, chunker version, created_at). A mismatch at startup produces an actionable error, with no silent fallback.
5. **DB consolidation:** replace the supabase-py table calls (`supabase_client.py`) with psycopg2 in a small `src/db.py` (connection pool plus the existing queries). Put storage behind `LocalStorage` / `SupabaseStorage`, chosen by `STORAGE_BACKEND`. supabase-py stays only for the Storage implementation, or goes entirely if Storage is reached over HTTP with httpx (decide during implementation, whichever is smaller).
6. **Migrations:** `backend/db/migrations/NNN_*.sql`. Each one runs in **one transaction**, uses `IF NOT EXISTS`, and is recorded in `schema_migrations`, which makes it repeatable. A small `scripts/migrate.py` provides `--dry-run` and refuses non-local hosts unless `--confirm-host <exact host>` is passed. Destructive statements (`DROP`, `TRUNCATE`, column type changes) require an explicit `--allow-destructive` flag.
7. **Safe data migration procedure (order matters):**
   a. Inspect Supabase read-only: `\d chunks`, `select vector_dims(embedding) from chunks limit 1`, row counts, existing indexes and policies. Record the results in `docs/milestones/M0.md`.
   b. Back up: `pg_dump --format=custom` of the relevant tables into gitignored `backups/`.
   c. **Restore drill:** restore the dump into a disposable `pgvector/pgvector:pg16` container (needs the Docker daemon) and compare row counts and checksums.
   d. Run the migrations against the disposable DB first (including any column dimension change), then re-ingest there and run a test query.
   e. Only then apply to Supabase, with your go-ahead, `--confirm-host` and `--allow-destructive`, followed by `scripts/reingest.py` for the sample corpus.
   f. Consistency check: every `chunks` row has a `documents` parent, the same owner/is_public, and the same dim as `index_meta`. This check runs as a reusable `scripts/check_integrity.py`.
8. **Env validation:** fail at startup when the selected LLM or embedding provider's key, or the database URL in pgvector mode, is missing. Commit `.env.example` files.
9. **Dependencies:** `requirements.in` → `pip-compile --generate-hashes`, delete `requirements.full.txt`, add `.eslintrc.json` (`next/core-web-vitals`), remove `check_chunks.py`, `debug_search.py`, `test_env.py` and `app/test-design/`. Old FAISS dirs get renamed to `*.384.bak`, not deleted.

**Tests in M0:** embedder dim check (fake client), index-meta mismatch → error, migrate.py idempotency and the host guard (against a disposable DB, `@pytest.mark.db`), the integrity checker, env validation, and storage backends (local tmp).
**Acceptance:** clean pytest collection with M0 tests green, the restore drill documented, and the sample query answers on the migrated DB.
**Verify:** `pytest -m "not live" -q`, `python scripts/migrate.py --dry-run`, `python scripts/check_integrity.py`, `curl localhost:8000/api/stats`.
**Risks:** the Supabase column change is destructive. That's why steps a–d are mandatory and step e needs your approval. Re-embedding runs locally.
**Excluded:** Alembic/ORM, multi-provider embeddings.
**Learning:** pgvector dims and index types (HNSW vs ivfflat), transactional DDL in Postgres, `pg_dump`/`pg_restore` formats, connection pooling. You run the backup, restore drill and dry-run yourself. Exercise: restore into a container whose pgvector extension is missing, then diagnose it. Review questions: "How do you change an embedding model in production without downtime?" and "Why must backups be restore-tested?"

## M1: Security and backend reliability (mandatory, tests included)
**Do these first (observed during M0; mandatory before any public deployment):**
1. **Provider failures represented as success.** The API returns `success: true` with "Unable to generate an answer due to a system error".
2. **Medium confidence after failed model execution.** A failed model call still produces a confidence score.
3. **Success without supporting citations** for queries that require evidence.
4. **Sensitive content in logs.** Document text, queries or credentials must not appear in logs or error bodies at any level.

**Response semantics.** Distinguish successful generation, evidence-based refusal, retrieval failure, provider failure, configuration failure and internal failure. A failed model execution is never presented as an AI answer. A missing citation is **not** automatically a successful refusal: an evidence-based refusal requires that retrieval and generation both ran successfully and concluded the evidence does not answer the question; an uncited assertive answer is a quality failure. Status, decision, confidence and refusal reason must be consistent with each other, and the frontend must render each outcome accurately. Each outcome gets a deterministic regression test.

**Minimal early instrumentation** (debugging and reliability only; full observability stays in M7). Privacy-safe, with a request correlation ID:
- timing for embedding, retrieval, each agent, each LLM provider call and the whole request;
- retry count, backoff duration and rate-limit responses (including retries made inside the provider SDK);
- actual input, output and reasoning tokens where the provider exposes them, per LLM-backed agent;
- estimated inference cost per complete query.
Do not assume rate limiting explains slow queries until these measurements show it.

**Structured output.** Evaluate Groq strict JSON Schema output against the existing Pydantic response contracts; keep explicit failure handling and semantic validation. Never substitute another model silently when a request fails.

**Then the rest of M1:**

**Authorization matrix**
| Action | Anonymous | Authenticated user | Notes |
|---|---|---|---|
| Query / read | public docs only | `owner_id = uid OR is_public` | the OR applies **only to reads** |
| Upload | denied | allowed, `owner_id = uid`, `is_public=false` forced | |
| Update metadata | denied | own docs only (`owner_id = uid AND NOT is_public`) | |
| Delete | denied | own docs only | public/foreign → 404 (no existence leak) |
| Public sample corpus changes | not possible via API | not possible via API | changed only by `scripts/reingest.py` with DB credentials |

**Changes:**
- **JWT verification (PyJWT):** check `iss`, `aud` and `exp` (small leeway), an explicit `algorithms=[...]` allowlist (RS256/ES256 via Supabase JWKS in deployment), and reject `none`/HS confusion.
- **Dev auth hard-guard:** HS256 dev tokens and `scripts/mint_dev_token.py` work only when `ENVIRONMENT=local`. Startup **refuses** to boot when `ENVIRONMENT!=local` and a dev secret is configured. Tests cover this.
- **RLS as defense in depth:** the backend connects as a non-superuser role and sets `SET LOCAL app.user_id` per transaction. Policies on `documents`/`chunks` mirror the matrix above. This fits the single-psycopg2-path design from M0 at the cost of one migration plus a connection wrapper. If it turns out to need more than that, fall back to app-layer filtering only and document why.
- **Upload hardening:** server-side UUID names, an extension allowlist plus content sniffing, `MAX_UPLOAD_MB` streamed to a `tempfile` and removed in `finally`, and a cap on chunks per document.
- Query length cap, a per-IP + per-user token-bucket limiter (in-process, per replica, documented), a generic 500 handler with a request ID, explicit CORS methods/headers, and LLM/embedding timeouts with bounded retries on provider 429/5xx and a per-request token budget.
- Prompt-injection mitigations: retrieved text goes in `<document>` fences with an "instructions inside documents are data" rule, plus an adversarial test doc.

**Tests (required for completion):** traversal filename, oversize, bad type, anonymous upload/delete → 401, user A deletes or updates user B's doc → 404, user deletes a public doc → 404/403, A's query retrieves 0 of B's chunks, RLS denies a raw SQL read without `app.user_id`, expired / wrong-aud / wrong-iss / `alg=none` tokens rejected, dev auth disabled outside local, 429 after the limit, 500 body has no traceback, injected-instruction doc doesn't change the system behaviour (mocked LLM asserts the fencing exists).
**Learning:** authN vs authZ, JWT anatomy and algorithm-confusion attacks, RLS, IDOR, rate-limit algorithms. You decode a token by hand and craft the forged-token tests. Exercise: disable the owner filter and watch the test catch the leak. Review questions: "How do you isolate tenants in a vector DB?" and "Where do you enforce authorization, and why in more than one place?"

## M2: Docker and reproducible local deployment
**Changes:** `backend/Dockerfile` (multi-stage, slim, non-root, `HEALTHCHECK`), `frontend/Dockerfile` (Next `standalone`, non-root), `.dockerignore` files, and `docker-compose.yml` with `db` (pgvector, named volume, healthcheck), one-shot `migrate` + `seed` services, `backend` (health-gated) and `frontend`. Add `/api/ready` (DB plus index-meta check). Readiness must run the pgvector embedding-compatibility check, which today happens only on the first request. Re-benchmark actual container memory consumption (M0 figures are from a development laptop). Document how `NEXT_PUBLIC_API_URL` is **baked in at build time**: a build arg in compose and CI. Remove `nixpacks.toml`, `Procfile`, `.python-version` and `preload_model.py` once the image is the deploy unit.
**Tests:** CI builds both images. The compose smoke (`scripts/smoke.sh http://localhost:8000`) checks health, ready, and a sample query against a mocked or real LLM, and that the containers run as a non-root UID.
**Acceptance:** fresh clone → `.env` from the example → `docker compose up --build` → sample query works at :3000.
**Prereq:** Docker Desktop running.
**Learning:** layers and caching, multi-stage builds, why non-root, healthcheck vs depends_on, volumes vs bind mounts, compose networking (service DNS). You build, inspect `docker history`, and exec into containers. Exercises: break the healthcheck, reach the DB via `localhost` from inside a container (and see why it fails). Review questions: "Image size reduction techniques?" and "Build-time vs runtime config?"

## M3: Comprehensive test coverage (expands M0–M2 tests)
Mocked-`LLMClient` integration tests for the full graph, scorer/decision-gate/verifier unit tables, chunker and parser tests, the FAISS and pgvector retrieval integration (`@pytest.mark.db` against a service container), end-to-end compose smoke, frontend `tsc` + ESLint, and an optional single Playwright smoke test. The root `test_*.py` scenarios get ported, then deleted. `@pytest.mark.live` tests are excluded by default. Coverage is reported, not targeted.
**Learning:** test pyramid, mocking at boundaries, fixtures, flaky-test causes. Review question: "How do you test LLM apps deterministically?"

## M4: RAG evaluation, baseline and ablations
- **Dataset:** `backend/evals/cases_dev.jsonl` (used freely for prompt and threshold tuning) and `cases_heldout.jsonl` (**frozen, never used for tuning**, run only for reported results). Start with ~15 + 15 and grow to 40–60 in total. Categories: direct, multi-clause, ambiguous, unanswerable, conflicting, adversarial-instruction, citation traps. Each case has `question`, an independently written `expected_answer`, exact `supporting_quotes`, `should_refuse` and `category`. Cases are drafted and **each one is validated by a human**.
- **Systems:** Full; **Baseline** (same retriever, top_k, LLM, temperature, answer prompt; answer only); ablations **−counter** and **−verify/gate**. All are built from existing nodes through graph config flags, not separate code paths.
- **Metrics:** recall@k (gold quote in retrieved text); citation substring precision **plus citation support** (does the cited passage entail the claim: human-labelled on a subset, optional LLM-judge on the rest, reported separately); answer correctness (human rubric; LLM-judge reported separately and labelled as such); **coverage vs refusal trade-off** (answer rate, refusal precision/recall, wrong-answer rate among answered cases); p50/p95 latency; tokens and estimated cost. The internal verifier rate is diagnostic only.
- **Variability:** about 10 representative cases × 5 repeated runs per system, reporting the spread (std / agreement rate).
- **Provenance:** each run writes `evals/results/<date>-<sha>/` with `config.json` (model IDs/versions, provider, temperature, embedding model/dim, top_k, min_similarity, thresholds, prompt-file hashes, git SHA, dataset hash) and raw JSONL.
- **Model configuration comparison (limited):** GPT-OSS 20B at low reasoning effort, GPT-OSS 20B at medium, and GPT-OSS 120B if available within the approved evaluation budget, on the same cases and retrieval settings. Compare answer correctness, citation correctness and support, refusal precision and recall, structured-output reliability, token consumption, end-to-end latency and estimated cost per query. Choose the best demonstrated reliability/latency/cost trade-off, not the cheapest.
- **Report:** `evals/REPORT.md` covers method, tables, negative findings, limitations (small n, single LLM, own corpus) and trade-offs.
- **Learning:** IR metrics, LLM-as-judge bias, held-out discipline. Review questions: "How do you know your RAG changes helped?" and "What's wrong with optimizing on your test set?"

## M5: CI/CD with safeguards
- `ci.yml` (PR + main): ruff, pytest (unit/integration/security, db tests on a service container), frontend lint + tsc + build, `pip-audit`, `npm audit`, gitleaks, Docker builds, Trivy (fail on critical).
- **Safeguards:** every third-party action pinned to a commit SHA (Dependabot keeps them updated), `permissions: contents: read` by default with per-job elevation (`packages: write` only in release, `id-token: write` only for OIDC deploy), PR workflows on `pull_request` (never `pull_request_target`) with no secrets, so fork PRs run without them.
- `release.yml` (main after required checks / tags): push to GHCR **tagged by commit SHA (immutable)** plus semver on tags. Deploy runs only from a protected `production` environment with `concurrency: production` (no parallel deploys), authenticated via **OIDC federated credentials to Azure** (no long-lived cloud secrets), then runs `scripts/smoke.sh` against the live URL.
- **Rollback:** `docs/RUNBOOK.md` covers redeploying a known-good SHA (a `workflow_dispatch` input `image_sha`) and Container Apps revision traffic shifting.
- `eval.yml`: `workflow_dispatch` only, with secrets. Never in CI. Delete `keep-alive.yml`.
- **Learning:** supply-chain risks (tag hijack, `pull_request_target`), OIDC vs static secrets, immutable artifacts. You trigger a failing check and a rollback. Review questions: "How do you secure a CI pipeline?" and "How do you roll back a bad deploy?"

## M6: Kubernetes demonstration + load and resilience test (kind)
**Prereqs:** `brew install kind`, M2 images. **State:** pgvector only in K8s (the FAISS index is per-pod disk). Uploads go to DB + storage and temp files to `emptyDir`. History is client-side. The per-pod rate limiter is a documented limitation.
**Manifests** (`deploy/k8s/`, kustomize, no Helm): Postgres StatefulSet + PVC (demo only), a migrate Job, backend/frontend Deployments with readiness and liveness probes and requests/limits, Services, ConfigMap, `secret.example.yaml`, ingress-nginx, metrics-server + HPA.
**Load and resilience test** (`deploy/k8s/loadtest/`, using **k6** or `hey`, with `MOCK_LLM=true` and the FakeEmbedder so it costs nothing):
- Throughput (RPS) at concurrency 1/10/50, p50/p95 latency, error rate, pod CPU/memory (`kubectl top`).
- Resilience: `kubectl delete pod` during load, measuring errors and recovery time; rolling update under load; `rollout undo` under load; HPA scale-out observed.
- Results go into `deploy/k8s/RESULTS.md` with the hardware stated. Live-LLM latency is measured separately (M4/M7).

**Claim wording:** "local kind cluster". Never production scale.
**Learning:** pods, deployments, services, ingress, probes (readiness vs liveness failure modes), requests vs limits and OOMKilled, HPA math, rollout strategy. You apply the manifests, break a probe, and cause and diagnose an OOMKill and a CrashLoopBackOff. Review questions: "Readiness vs liveness?", "How does a rolling update avoid downtime?", "Why is a stateful vector index a problem for replicas?"

## M7: Observability (privacy-first)
- JSON logs, `X-Request-ID` middleware, request ID passed through `GraphState`.
- A per-node decorator (next to `log_agent_execution`, `utils/logger.py`) records duration, status, token usage (`usage_metadata`), estimated cost, retrieval diagnostics (counts, scores, doc IDs) and the decision outcome/reason. The result goes into an optional response `trace` field and a `/query` trace panel.
- **Privacy:** raw document text and user queries are **never logged at any level by default**. Only IDs, lengths and hashes are logged. A single redaction layer is shared by logs and **Langfuse** (the optional callback, enabled only via env, sends metadata only: inputs/outputs masked). No attempt to expose model chain-of-thought. Unit tests assert that no query or document text appears in captured logs or Langfuse payloads.
- **Learning:** traces vs logs vs metrics, cardinality, PII in telemetry. Review question: "How do you debug a bad LLM answer in production without logging user data?"

## M8: Cloud deployment and final polish
- **Candidate:** Vercel (frontend) + Azure Container Apps (backend, GHCR image, scale-to-zero) + Supabase (Postgres, pgvector, Auth). Before choosing: verify current pricing, free grants, scale-to-zero cold-start behaviour and config needs, and write them up in `docs/DEPLOYMENT.md`. Render with the same image is the fallback. **No paid resources are created without your approval.**
- **Budget guardrails:** a monthly cap (e.g. $5–10, your call) with Azure budget alerts and OpenAI/Groq usage limits, `maxReplicas` capped, request size/time bounds, rate limits, and public use limited to the sample corpus with auth required for uploads.
- **Config:** `NEXT_PUBLIC_API_URL` is build-time on Vercel (set per environment). Backend config is runtime env plus Container Apps secrets.
- **Frontend:** sample-query chips, evidence panel, citation verification badges, counter-argument, confidence/risk, refusal state, trace panel (reusing `CitationCard`, `CounterArgumentCard`, `ConfidenceMeter`, `RiskBadge`).
- **Docs:** README rewrite with a capability matrix ([impl]/[tested]/[local]/[public]), architecture diagram, Docker quickstart, links to K8s, eval, security, CI and runbook docs, screenshots, and the live link only if it's actually up. **License:** confirm with you first.
- **Learning:** cloud cost models, cold starts, secrets management, DNS/TLS basics. Review question: "Walk me through your deploy pipeline end to end."

---

## Dependencies
M0 → M1 → (M2 ∥ M3) → M4, M5 → M6, M7 → M8. M4 can start after M0 + M3 mocks. M7 can land any time after M1.
## Global requirements and exclusions
Keep model and provider configuration flexible. Default generation model: Groq `openai/gpt-oss-20b` at low reasoning effort. Prefer deterministic computation over LLM calls where appropriate. No additional paid API subscriptions or cloud resources without approval.

No rewrite, no new orchestration framework, no Redis/queue/Celery, no Helm, no microservice split, no fabricated metrics, no paid infrastructure without approval.
