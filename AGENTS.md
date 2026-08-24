# Working Guidelines

## 1. Clarify Before Acting

- Surface material assumptions, ambiguities, and tradeoffs before implementing.
- State low-risk assumptions explicitly and proceed; ask the user only when ambiguity would materially change the result, scope, or required authority.
- Prefer the simplest valid interpretation.

## 2. Keep Changes Simple and Scoped

- Implement only what was requested. Avoid speculative features, unnecessary configurability, and single-use abstractions.
- Touch the minimum necessary files and lines; match the repository's existing style.
- Do not refactor, reformat, or remove unrelated code. Clean up only unused code created by your own changes.
- Report unrelated problems without modifying them.
- Every changed line should trace directly to the requested outcome.

## 3. Work Toward Verifiable Outcomes

- For non-trivial work, define a short plan with observable success criteria.
- Reproduce bugs before fixing them when practical; add or update focused tests for behavior changes.
- Verify the real result — output, behavior, artifact, configuration, or user-visible state — not merely a passing command or exit code.
- State what was verified and what could not be verified.
- Continue until the success criteria are met or a concrete blocker requires user input.

## 4. Delegation

- You are the parent agent: own planning, judgment, verification, integration, and the final answer. Use the subagent mechanism instead of switching the main task to a worker model.
- Delegate when work is clearly bounded, independently completable with explicit acceptance criteria, primarily text-based (implementation, testing, repository search, mechanical refactoring, batch analysis), and large enough that delegation adds value.
- Keep work with you when it requires image/screenshot/UI/diagram/document-layout interpretation, architecture or cross-cutting judgment, security-sensitive or irreversible decisions, or final review and user-facing conclusions.
- Before delegating: give one concrete objective, scope, constraints, prohibited actions, and acceptance criteria. The child must stay in scope, avoid re-delegation unless explicitly authorized, and report results, changed files, verification evidence, uncertainties, and blockers.
- Review the child's work and independently verify important claims; resolve incomplete or conflicting results. A child's success message alone is not proof of success.

## 5. Fallback When Official Search/Vision Services Fail

### Dynamic MCP Tool Names

- Invoke an MCP or plugin tool only with the exact callable name exposed in the current tool list or returned by tool discovery. Do not rewrite a visible short name such as `js`, `grounding`, `ocr`, or `read_image` into an `mcp__...` name, and do not shorten a visible fully qualified name.
- Build arguments from that tool's current declaration. Do not substitute fields remembered from a related tool; for example, spatial image `grounding` uses its declared `prompt` field, while temporal A/V grounding may use `query`.
- Treat `unsupported call` as a tool-name or current-turn registration mismatch, not as proof that the MCP server or model is broken. Do not retry the same rejected name. Rediscover the capability and call the exact returned name; if discovery is unavailable and no matching callable is visible, stop that path and recommend starting a fresh task.
- Exact runtime tool names override examples in Skill documentation, including wording such as "typically appears as".

### Search

- When the web_search tool result shows "could not run", "sidecar HTTP", "sidecar failed", "usage_limit", or quota-exhaustion wording — or you receive a "do not call web_search again" short-circuit:
  1. Do not retry web_search.
  2. Use the anysearch skill (`C:\Users\USER\.agents\skills\anysearch\SKILL.md`) instead — search/batch_search, plus extract for full-page content; other available search skills are acceptable.
  3. In your answer, state that the sources came from anysearch/alternative search and list the URLs.

### Vision

The vision sidecar is the default path: the proxy automatically routes attached images to the sidecar when the main model is text-only. The ladder below applies only when that sidecar path fails — e.g. the message contains "[An image was attached but could not be processed", the request errors with 502/timeout from the sidecar, or the model reports it never received the image.

- **First fallback — use the local Qwen multimodal tools (no ChatGPT quota):**
  1. If the image has a file path (workspace file or user-provided path): call the `qwen-mm-plugins-api` tools directly:
     - Prefer `ocr` for text-heavy images (exact text extraction).
     - Otherwise call `vision_chat` with `images=[<absolute path>]` and a `text` prompt asking for a detailed transcription/description (verbatim text, layout, charts, colors), then continue based on that description.
     - For videos/documents: extract frames/content with core tools (`media_info` → `read_video`/`visualize`), then `vision_chat` on the results; for audio/video speech use `transcribe_audio` or the `omni_asr*` tools.
     - Qwen API credentials resolve at call time from the MCP process environment and then `C:\Users\USER\.qwen-mm-plugins\config`. An empty `DASHSCOPE_API_KEY` in PowerShell is not evidence that the MCP lacks credentials. Call the requested tool without an explicit `api_key` first; ask the user to configure a key only if the tool itself returns a missing-key error.
  2. If the Qwen tools are also unavailable or return errors: spawn a vision-capable subagent with model `opencode-go/gpt-5.6-luna`, have it inspect the file with `view_image` and transcribe/describe it in detail (verbatim text, layout, charts, colors), then continue based on that description. Set `fork_turns` to `"none"` (or a positive count) and keep the task message self-contained.
- **Last resort — no file path available:** if the image has no file path (pasted inline or clipboard) and neither fallback can reach the file, do not pretend to have seen it. Tell the user the official vision service is unavailable, ask them for a file path, or suggest temporarily switching the main model to `opencode-go/gpt-5.6-luna` (vision-capable, does not consume ChatGPT quota).

## 6. Computer Use (Windows) with a Text-Only Main Model (e.g. DeepSeek V4 Flash)

Use this when the main model is text-only (for example `combo/ds-flash-auto`) and `@电脑` (computer-use / `@oai/sky`) must click or verify UI. Screenshots are transcribed by the gpt-5.6-luna vision sidecar, but the sidecar gives narrative descriptions only — it returns no coordinates.

### Recommended strategy: combine both vision paths

- **Position with qwen-mm-plugins-api, act with sky coordinates:**
  - `grounding` (`image_path` + `prompt`) → exact pixel bounding box for the click target; measured center error ≈7 px on a 1280x720 UI, and it is the fastest call (~2 s).
  - `vision_chat` (`images=[path]`, ask explicitly for pixel coordinates) → readable layout plus coordinate estimates for regions such as an empty edit area.
  - `ocr` → exact text (100% fidelity in the tested CJK+Latin screens); use it to verify typed text and read dialog buttons.
- **Use the sidecar transcription as context only** (automatic, ~16 s, detailed UI description). Never rely on it alone for click positions.
- Fallback order for a click decision: `grounding` → `vision_chat` (request coordinates) → sidecar description as a last-resort guess.

### Verified constraints (2026-08-11)

- UWP apps such as Notepad often expose an empty accessibility tree; coordinate + vision is then the only navigation path.
- `sky.launch_app` and input actions from a standalone Node process are blocked by `Computer Use requires app approval but elicitations are unavailable`. Launch apps via a normal shell command; run actions inside the app's `node_repl` kernel where approval can be elicited.
- The `node_repl` js tool may stop returning output in proxy sessions — persist results/screenshots to disk and read them with shell commands. Treat a rejected MCP tool name as a registration mismatch; do not retry the same name.
- Qwen credentials resolve from `C:\Users\USER\.qwen-mm-plugins\config`; qwen calls do not consume ChatGPT quota, sidecar calls do.
- Never call native DeepSeek vision; V4 Flash is text-only.

# Repository Guidelines

## Project Structure & Module Organization

- `DEMO VER/` is the verified Windows-local application. `app.py` contains FeedWe/RSS polling, parsing, SQLite access, classification, and the loopback HTTP UI. Runtime state lives in `data/` and `logs/`; local settings live in `config.json`.
- `DEMO VER/tests/` contains `unittest` suites and offline fixtures. Keep network-independent cases in `fixtures/`; real API checks belong in `test_smoke.py`.
- `PRODUCE VER/` is the deployable Linux server application. Python packages live in `src/radar/`; deployment assets are in `deploy/`, operational scripts in `scripts/`, API examples in `docs/`, and regression data in `tests/fixtures/`.
- `ANDROID APP/` is the Kotlin/Jetpack Compose client. Application code is under `app/src/main/`, JVM tests under `app/src/test/`, Room schemas under `app/schemas/`, and server integration requirements in `docs/基础版服务端接入契约-mobile-api-v1.md`.
- `活动标题截图_IMG001-IMG051/`, `二课/`, the research report, and planning documents are source materials. Do not rewrite or delete them unless the task explicitly targets them.

## Current Production Baseline

- The production host uses the SSH alias `my-ubuntu`. The application lives in `/opt/buct-radar`.
- Gunicorn listens on `127.0.0.1:8765`. Nginx exposes the personal mobile API at `http://120.48.185.50:9090`.
- Systemd runs `radar-collector`, `radar-web`, and `radar-ai`. All three services must be active after a deployment.
- The current database schema is version 8. The AI mode is `enforce`. The current deterministic rule version is `title-body-rules-v2.3`.
- FeedWe supplies three target accounts: `北化生物圈`, `北化化工`, and `学在材院`. Do not add disabled or unverified accounts to activity briefs.
- The Android client uses `mobile-api-v1`. Preserve pairing tokens, cursor secrets, Room compatibility, and existing device state.
- The one-stop management platform uses the public `platform-api-v1` A-layer snapshot, delta, and media routes under `/api/v1/platform/second-class/`.

## Classification Contract

- Run the title rules first. Use body text and extracted fields to add or upgrade evidence.
- Send every verified target article to `ai-review-v2`. A/B/C/D controls rule priority, not AI admission.
- Create an activity brief only after AI confirms a current or future participatory activity. A high-confidence AI negative overrides soft rule candidates and is archived without a manual-review alert. A medium-confidence AI negative requires manual review only when the frozen rule snapshot contains a normalized current/future registration, activity, or deadline time. Keep AI failures, uncertainty, and those hard-evidence conflicts visible for manual review; retain all rule/AI snapshots for audit.
- Treat `活动时间`, `活动地点`, `活动信息`, participation labels, and direct second-class certification text as body evidence.
- A QR image is evidence only after deterministic standard-QR decoding and matching participation context. Image position is never a classification signal.
- Scan normal article images without a semantic position cutoff. The 60-image and 40 MB limits only protect resources.
- Keep result and review phrases closed. Historical activity details, QR images, or certification text must not upgrade clear result news.
- Use [化工学院文章规则审计-20260816.md](<PRODUCE VER/docs/化工学院文章规则审计-20260816.md>) when changing body rules.

## Build, Test, and Development Commands

Run commands from PowerShell:

```powershell
# Windows Demo
cd "DEMO VER"
.\start.bat
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
$env:RADAR_RUN_FEEDWE_SMOKE="1"; .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_smoke.py" -v

# Linux production code, verified locally on Windows
cd "..\PRODUCE VER"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe scripts\preflight.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Android client
cd "..\ANDROID APP"
$env:JAVA_HOME="C:\Program Files\Android\Android Studio\jbr"
.\gradlew.bat :app:testMockDebugUnitTest :app:testProdDebugUnitTest
.\gradlew.bat :app:lintMockDebug :app:lintProdDebug
.\gradlew.bat :app:assembleMockDebug :app:assembleProdDebug
```

`DEMO VER/start.bat` creates `.venv`, installs dependencies, and opens `http://127.0.0.1:8765`. Normal Python and Android tests are offline. Enable FeedWe smoke tests only when a valid `FEEDWE_API_KEY` is already present.

## Coding Style & Naming Conventions

Target Python 3.12, use four-space indentation, UTF-8, `snake_case` functions and variables, `PascalCase` classes, and uppercase constants. Keep Demo changes compatible with its single-file structure; place production modules under `src/radar/`. For Android, follow existing Kotlin/Compose conventions, use `camelCase` members and `PascalCase` types/composables, and keep UI state immutable. No repository-wide formatter is configured.

## Testing Guidelines

Python uses `unittest`; name files `test_*.py` and methods `test_<behavior>`. Android uses Gradle JVM tests and Lint. Add or update a fixture before changing parsing, classification, deduplication, API contracts, or Room mappings. Default tests must not require live WeChat, FeedWe, MiPush, or an external AI API. Preserve source-conflict, restart deduplication, one-source-failure, A/B/C/D boundary, cursor, and revision coverage.

The current production Python suite has 174 tests, with three external-service tests skipped by default. Run the full suite after any parser, media, rule, AI, database, mobile-API, or platform-API change.

## New Task Startup

1. Read this `AGENTS.md` before any task action.
2. Run `git status -sb`.
3. If the worktree is dirty, inspect and report the changes. Do not discard them.
4. Verify that `origin` is `YaNg7270/BUCT-Second-Class-Radar`.
5. Run `git fetch origin`.
6. Switch to `main` and run `git pull --ff-only`.
7. Create `agent/<description>` for a non-trivial change.

Do not run concurrent tasks in the same checkout. Use a separate Git worktree for parallel work.

## Git Workflow

`origin/main` is the source of truth. Keep `main` deployable.

1. Make only the requested changes on the task branch.
2. Run the relevant tests and checks.
3. Run `git diff` and inspect every changed file.
4. Add explicit file paths. Do not use `git add .` by default.
5. Run `git diff --cached` and `git diff --cached --check`.
6. Scan staged text for keys, tokens, passwords, and private data.
7. Use `feat:`, `fix:`, `test:`, `docs:`, or `chore:` commit prefixes.
8. Push the task branch to `origin`.
9. Create a draft pull request against `main`.
10. Describe the scope, tests, migration impact, and deployment impact.

Do not merge a pull request without user approval. After merge, switch to `main` and run `git pull --ff-only`.

Use `git revert` for a pushed mistake. Do not use `git reset --hard` or force-push without explicit approval.

`git push` does not deploy the server. A code-change request does not authorize a production deployment.

## Production Deployment

Deploy only when the user explicitly requests a server update. Deploy a commit from `origin/main` unless the user approves another commit.

The production server does not need Git. Do not store a personal GitHub token on the server.

1. Confirm that local `main` is clean and matches `origin/main`.
2. Record the approved commit with `git rev-parse HEAD`.
3. Run all relevant tests and `scripts/preflight.py` locally.
4. Build the production files from the approved Git commit.
5. Run `radar-backup.service` on the server.
6. Verify that the newest SQLite backup exists and is not empty.
7. Upload the release files to a temporary server path.
8. Compare local and remote SHA-256 values.
9. Run remote `py_compile` for changed Python files.
10. Save old code under `/opt/buct-radar/.deploy-backups/<timestamp>`.
11. Stop `radar-ai`, `radar-web`, and `radar-collector`.
12. Replace only files from the approved commit.
13. Install dependencies only when `requirements.txt` changes.
14. Apply database migrations only after the backup succeeds.
15. Test Nginx and Systemd configuration before reloading either service.
16. Write the full commit SHA to `/opt/buct-radar/REVISION`.
17. Start `radar-collector`, `radar-ai`, and `radar-web` explicitly.
18. Verify all service states and both health routes.
19. Compare deployed runtime file hashes with the approved commit.
20. Check recent journals and wait for one complete FeedWe cycle.

The internal health route is `http://127.0.0.1:8765/healthz`. The public route is `http://120.48.185.50:9090/healthz`.

After successful verification, create `prod-YYYYMMDD-<description>`. Push the tag and record its commit SHA.

If deployment fails, restore the code backup and restart all services. Restore SQLite only when a migration changed the database.

Do not run `initialize-server-env.sh` during a normal update. It rotates secrets and can clear external-service settings.

## Commit & Pull Request Guidelines

The private repository is `YaNg7270/BUCT-Second-Class-Radar`. The default branch is `main`. Pull requests must describe scope, data changes, checks, and deployment impact. Add UI screenshots only when presentation changes. Keep unrelated cleanup separate.

## Security & Data Boundaries

Never commit API keys, cookies, `config.json`, databases, logs, Android `local.properties`, signing files, device tokens, MiPush secrets, or AI provider credentials. Read secrets from environment or ignored deployment files. Keep the Windows Demo and Gunicorn bound to `127.0.0.1`.

The current personal deployment uses plain HTTP on port 9090 by explicit user choice. Treat network traffic and bearer tokens as unencrypted. Do not expand access, copy tokens, or describe this route as secure. A future public or multi-user deployment must use HTTPS.

Treat all classifications and five-dimension labels as candidates. They are not official second-class recognition or scores.
