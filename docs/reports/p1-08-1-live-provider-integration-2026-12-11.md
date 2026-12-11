# P1-08.1 — Live OpenAI and Gemini Integration (Preparation & Offline Verification)

Date: 2026-12-11. Branch: `feature/P1`.
Scope: Real OpenAI and Gemini transport wiring, trusted `.env` credential loading, versioned Standard-tier destination/pricing profiles, durable qualification ledger integration, and strict offline verification prior to owner authorization of live requests.

## Implementation summary

- **Trusted `.env` loader (`src/ai_assistant/config.py`):** Added `read_trusted_dotenv`, `load_dotenv_settings`, `load_live_qualification_settings`, `valid_live_api_key`, `is_ci_environment`, and `Settings.provider_credential`. Credentials are read only from an explicit, absolute, owner-ACL NTFS `.env` path without mutating `os.environ` or exposing secrets in `repr`, JSON dumps, or exception chains. `load_settings()` remains process-env-only with `enable_live_providers=False` and mock/empty defaults.
- **Browser chat runtime isolation (`src/ai_assistant/api/app.py`):** `create_app` rejects `settings.enable_live_providers=True`, keeping ordinary browser chat strictly in mock/offline mode until runtime activation is separately authorized.
- **Durable live ledger (`src/ai_assistant/storage/ledger.py`, `src/ai_assistant/storage/database.py`):** Added `LedgerRecords.ensure_rate` (idempotent exact-match rate registration rejecting tariff tampering) and `open_durable_live_ledger` (refusing `:memory:`, pinning the project root and `data/` directory on NTFS, running restart reconciliation, and preserving prior settlements and `UNCERTAIN` holds).
- **Versioned destination & Standard-tier pricing profiles (`src/ai_assistant/llm/profiles.py`):** Defined `ReviewedLiveProfile` and `REVIEWED_LIVE_PROFILES` with exact model IDs, endpoints, transport APIs (`openai_chat`, `openai_responses`, `gemini_generate_content`), effective UTC intervals (`2026-12-06` to `2027-01-01`), integer micro-USD rates, and bounded qualification caps (`<= 250,000` micro-USD = `USD 0.25`).
- **Guarded live transport & harness (`src/ai_assistant/llm/adapters.py`, `src/ai_assistant/llm/gateway.py`, `src/ai_assistant/llm/live_harness.py`):**
  - Added `ModelGateway.paid_live` and `_GuardedLiveTransport` using `httpx.AsyncHTTPTransport(verify=True, trust_env=False, proxy=None, retries=0)` with `follow_redirects=False`, `max_redirects=0`, `max_retries=0` (OpenAI), `HttpRetryOptions(attempts=1)` (Gemini), `service_tier="default"`, `store=False`, single-send per reservation, endpoint/body/hosted-tool checks, secret leak detection, and no trust in fixture response headers when `live=True`.
  - Added `LiveHarness.execute_live`, `run_authorized_provider_qualification`, and explicit CLI `python -I -B -m ai_assistant.llm.live_harness` (`--list-profiles` and guarded `--execute`).
- **Offline tests & dedicated opt-in selector (`tests/provider/test_live_provider_integration.py`, `tests/provider/live_qualification_suite.py`):** Added offline tests covering `.env` ACL/symlink/hardlink/redaction/CI checks, HTTP runtime lockout, durable multi-session ledger persistence, OpenAI Chat/Responses and Gemini wire shapes, redirect/429/timeout `UNCERTAIN` holds, and budget/egress denials.

## Proposed live-run profiles awaiting explicit owner approval

No live provider requests were sent during this implementation and offline verification turn.

| Field | Proposed OpenAI Qualification Run | Proposed Gemini Qualification Run |
| --- | --- | --- |
| Profile key | `openai-gpt-6-luna-standard-2026-12` | `gemini-3.5-flash-lite-standard-2026-12` |
| Provider / Model | `openai` / `gpt-6-luna` | `gemini` / `gemini-3.5-flash-lite` |
| Endpoint & API | `https://api.openai.com/v1/chat/completions` (`service_tier="default"`, `store=false`, `reasoning_effort="none"`) | `https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent` |
| Standard Pricing (per 1M tokens) | Input `$0.10` (`100,000`), Cached `$0.01` (`10,000`), Cache-write surcharge `+$0.025` (`25,000`), Output `$0.50` (`500,000`); `>272k` input: `2x` input/cache, `1.5x` output | Input `$0.30` (`300,000`), Cached `$0.03` (`30,000`), Cache-write `0`, Output `$2.50` (`2,500,000`, thinking billed as output) |
| Max tokens per request | `4,096` input (wire-byte bounded), `512` output | `4,096` input (wire-byte bounded), `512` output |
| Request / Retry caps | `max_requests=4` (`LIVE-01`: 1, `LIVE-02`: 2, `LIVE-03`: 1), `max_retries=0` | `max_requests=4` (`LIVE-01`: 1, `LIVE-02`: 2, `LIVE-03`: 1), `max_retries=0` |
| Run deadline | `90` seconds | `90` seconds |
| Maximum run spend cap | `250,000` micro-USD (`USD 0.25`) | `250,000` micro-USD (`USD 0.25`) |
| Conservative 4-request hold bound | `5,632` micro-USD (`USD 0.005632`) | `10,036` micro-USD (`USD 0.010036`) |
| Shared ledger ceiling | Shared `27,000,000` micro-USD (`USD 27`) operational ceiling; `3,000,000` micro-USD (`USD 3`) reserve protected | Shared `27,000,000` micro-USD (`USD 27`) operational ceiling; `3,000,000` micro-USD (`USD 3`) reserve protected |

## Live provider results (current state)

| Provider | Test | Result | Reason |
| --- | --- | --- | --- |
| OpenAI | LIVE-01 | NOT RUN | Implementation and offline verification only; awaiting explicit owner live-run approval. |
| OpenAI | LIVE-02 | NOT RUN | Implementation and offline verification only; awaiting explicit owner live-run approval. |
| OpenAI | LIVE-03 | NOT RUN | Implementation and offline verification only; awaiting explicit owner live-run approval. |
| Gemini | LIVE-01 | NOT RUN | Implementation and offline verification only; awaiting explicit owner live-run approval. |
| Gemini | LIVE-02 | NOT RUN | Implementation and offline verification only; awaiting explicit owner live-run approval. |
| Gemini | LIVE-03 | NOT RUN | Implementation and offline verification only; awaiting explicit owner live-run approval. |

## Verification record

| Check / Command | Scope | Exact Result | Exit |
| --- | --- | --- | --- |
| `.\.venv\Scripts\ruff.exe check --no-cache src tests` | Lint rules across `src` and `tests` | `All checks passed!` | `0` |
| `.\.venv\Scripts\ruff.exe format --check src tests` | Python formatting | `70 files already formatted` | `0` |
| `.\.venv\Scripts\mypy.exe --no-incremental --cache-dir <temp> --show-traceback` | Strict typing across package | `Success: no issues found in 52 source files` | `0` |
| `node --check src/ai_assistant/api/web/chat.js` | Browser chat JS syntax | Passed (no syntax errors) | `0` |
| `uv --no-cache lock --check --offline --python .venv/Scripts/python.exe` (`UV_NO_ENV_FILE=1`, `UV_OFFLINE=1`, `UV_PYTHON_DOWNLOADS=never`) | Offline lockfile check | `Resolved 92 packages in 1ms` | `0` |
| `.\.venv\Scripts\python.exe -I -B -m ai_assistant.llm.live_harness --list-profiles` | Offline profile catalog smoke | Valid JSON output for all 5 reviewed profiles | `0` |
| `.\.venv\Scripts\python.exe -I -B -m pytest -q -p no:cacheprovider --tb=short -ra -o asyncio_default_fixture_loop_scope=function tests/provider/test_live_provider_integration.py` | New P1-08.1 offline suite | `8 passed in 13.12s` | `0` |
| `P104_RUN_BROWSER_FIXTURE=1` on `tests/integration/test_browser_chat.py` | Real Chromium CHAT-03 fixture | `3 passed in 36.88s` | `0` |
| `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1` on `tests/integration/test_windows_tool_paths.py tests/integration/test_windows_lpac.py` | Office strict Windows fixture probe | `5 failed, 39 passed, 8 skipped in 2.45s` (`WinError 1314` on 5 symlinks; 8 Git-LPAC skips due to absent `C:\Program Files\Git\cmd\git.exe`) | `1` |
| `P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `UV_OFFLINE=1`, `UV_NO_ENV_FILE=1`, `PYTHONDONTWRITEBYTECODE=1` full pytest | Complete office offline regression (329 collected) | `304 passed, 25 skipped in 140.61s (0:02:20)` (12 Git broker + 8 Git LPAC + 5 symlink skips) | `0` |

Strict `329/329` 0-skip confirmation (exercising the 12 real-Git, 8 Git-LPAC, and 5 NTFS symlink cases alongside all 304 office-passing cases) remains pending on the personal laptop (`D:\AI-Assistant`).

## Remaining blockers

- **Live provider execution:** Requires explicit owner approval of the proposed profiles/caps above, followed by running the authorized qualification suite outside CI and recording actual responses, sanitized request IDs, usage, and ledger settlements.
- **Browser chat live activation:** Ordinary browser chat remains strictly mock-only (`create_app` rejects `enable_live_providers=True`) until live qualification and runtime activation are separately approved.
- **Local inference & workspace/Git gates:** `LOCAL-NET-01/02`, `HW-01`, and real workspace/Git enrollment remain separate unstarted gates.
