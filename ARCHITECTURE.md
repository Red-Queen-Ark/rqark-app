# Architecture Overview

`rqark-app` is a stateless-library-style Python package that adds stateful session, provider, agent and memory management on top of the stateless `rqark-core` AI engine. It is the middle layer of the Red Queen Ark ecosystem, sitting between `rqark-core` (agent engine primitives) and the applications (`rqark-tui`, `rqark-cloud-web-ui`) and cloud services (`rqark-data-cloud`, `rqark-task`, `rqark-agent-cloud`).

## 1. Project Structure

```
rqark-app/
├── .gitea/                      CI workflows (PyPI publish) + PR template
├── example/                     Runnable usage examples (base, compact, storage)
├── src/rqark_app/
│   ├── app.py                   AgentApp entry point: chat loop, events, retry
│   ├── _app/                    Core wiring: AgentCore selection, event emitter, ChatHelper
│   ├── agent/                   AgentManager + built-in agents
│   ├── cloud/                   CloudAgentCore proxy + RQArkDataCloudClient
│   ├── compact/                 Context compaction and overflow detection
│   ├── config/                  ConfigManager, defaults, DirCache
│   ├── libs/                    IoHelper: JSON/YAML read/write helpers
│   ├── memory/                  MemorySettings + background TurnMemoryWriter
│   ├── prompts/                 System prompt parts (memory, state, skills, title)
│   ├── provider/                ProviderManager: priority ordering, rotation
│   ├── session/                 SessionManager + JSONL / cloud storage backends
│   ├── skills/                  SkillLoader: SKILL.md discovery and caching
│   ├── sop/                     SopManager + slash-command expansion
│   ├── tools/                   Tools: memory save/search, task, todo, skill
│   └── types/                   Shared dataclasses: Agent, Session, CloudConfig, events
├── tests/                       pytest unit + mocked cloud integration tests
├── pyproject.toml               Package metadata, deps, ruff/pytest config
├── AGENTS.md                    Agent/contributor rules
├── CONTRIBUTING.md              Commit, branch, PR, versioning and release rules
├── README.md                    Usage guide and quick start
├── LICENSE                      MIT License
└── uv.lock                      uv lockfile
```

## 2. High-Level System Diagram

```
                         ┌─────────────────────────────────────────────┐
                         │        Applications / Callers               │
                         │  rqark-tui · rqark-cloud-web-ui · users     │
                         └──────────────────────┬──────────────────────┘
                                                │ imports (library)
┌───────────────────────────────────────────────▼───────────────────────────────────────────────┐
│                                    rqark-app (this repo)                                      │
│                                                                                               │
│  ┌──────────────────────┐   ┌──────────────────────┐   ┌──────────────────────┐                │
│  │   AgentApp           │──▶│    SessionManager    │──▶│    SessionStorage    │                │
│  │  (app.py)            │   │  (session/manager)   │   │  JSONLStorage | CloudStorage   │       │
│  │  - chat()            │   └──────────────────────┘   └──────────┬───────────┘                │
│  │  - _loop() retry     │                                         │                           │
│  │  - event emitter     │   ┌──────────────────────┐              │                           │
│  │  - memory auto-write │──▶│   ProviderManager    │              │                           │
│  └───────┬──────────────┘   │ (priority + rotate)  │              │                           │
│          │                  └──────────────────────┘              │                           │
│          │ creates per turn                                     │                           │
│          ▼                                                      │                           │
│  ┌──────────────────────┐   ┌──────────────────────┐   ┌──────────────────────┐                │
│  │ create_core()        │──▶│  AgentCore (rqark-   │   │   ConfigManager      │                │
│  │ AgentCore /          │   │  core) · prompts ·   │   │  cloud.yml, agents/, │                │
│  │ CloudAgentCore       │   │  tools               │   │  providers.yml, sop/ │                │
│  └──────────┬───────────┘   └──────────────────────┘   └──────────────────────┘                │
│             │                                                                                 │
│             ├─▶ Compactor (context overflow → summary)                                        │
│             ├─▶ TurnMemoryWriter (background turn memory)                                     │
│             ├─▶ SkillLoader (SKILL.md skills)                                                 │
│             └─▶ SopManager (local .md / cloud SOPs)                                           │
└──────────────┬────────────────────────────────────────────────────────────────────────────────┘
               │ HTTP (httpx) Bearer token
               ▼
┌──────────────────────────────┐        ┌──────────────────────────────┐
│      rqark-data-cloud        │        │    LLM Providers             │
│  /api: users, agents,        │        │  OpenAI-compatible APIs      │
│  providers, sessions,        │◀───────│  (direct, or via             │
│  projects, memory, sops,     │  chat  │  /api/chat/{provider_id}     │
│  tasks, todos, user-config,  │ proxy  │  proxy when cloud configured)│
│  agent-defaults              │        └──────────────────────────────┘
└──────────────────────────────┘
               ▲
               │ (optional) rqark-task / rqark-agent-cloud consume
               │ the same data cloud APIs
```

Turn data flow:

1. Caller invokes `AgentApp.chat(content, agent, session_id, ...)`.
2. `SessionManager` creates or resumes a `Session`; `create_core()` builds an `AgentCore` (direct) or `CloudAgentCore` (proxied via data cloud) for this turn.
3. The last history chunk (`session.get_last_chunk_for_chat()`) + user message are sent to `core.chat(provider, history, agent.prompts, agent.tools, partial)`.
4. Events (`think`, `content`, `tool_calls`, `tool_result`, `usage`, `error`, `message`, `plan`) are emitted through `AgentAppEventEmitter`; plan updates are persisted on the session.
5. On `APIError`, `ProviderManager.report_failure()` counts failures; three consecutive failures rotate the provider. On context overflow, `Compactor` summarizes and the loop retries. Any other error is raised.
6. Session history is saved after each model call through the configured `SessionStorage`.
7. When a cloud client is present and `RQARK_MEMORY_AUTO_WRITE` is on, `write_turn_memory()` runs in the background and writes state, events and facts through `TurnMemoryWriter`.

## 3. Core Components

### 3.1 AgentApp (app.py)

- **Description**: Main orchestration class. Owns the provider/managers, exposes the `chat()` entry point, the `_loop()` retry/compaction loop, the event emitter API, and the background turn-memory writer (`write_turn_memory`, `drain_memory_writes`). Creates one `AgentCore` per turn and seeds `session.plan_items` back into it.
- **Technologies**: Python 3.14, asyncio, `rqark-core` `AgentCore`, `openai` SDK types (`APIError`).
- **Deployment**: Library class imported by consumers; no standalone server process.

### 3.2 Session subsystem (session/manager.py, session/storage/*)

- **Description**: `SessionManager` holds an in-memory map of `Session` objects and delegates persistence to a `SessionStorage`. Two implementations exist: `JSONLStorage` (one `.jsonl` file per session, written in a worker thread) and `CloudStorage` (sessions and messages via `rqark-data-cloud`, concurrent message fetches capped at 8). `Session` supports history chunks split by `SummaryMessage`, `revert_to(message_id)`, and plan item storage.
- **Technologies**: asyncio, `asyncio.to_thread`, JSONL files, httpx via `RQArkDataCloudClient`.
- **Deployment**: In-process; `CloudStorage` requires a configured data cloud. Cloud mode is the only source when configured (no local fallback).

### 3.3 Provider subsystem (provider/manager.py)

- **Description**: `ProviderManager` sorts `rqark-core` `Provider` objects by `priority`, tracks consecutive failures (`max_retries = 3`) and rotates to the next provider; supports `switch_to(index)`.
- **Technologies**: `rqark_core.types.provider.Provider`.
- **Deployment**: In-process.

### 3.4 Agent subsystem (agent/manager.py, agent/agents/*, types/agent.py)

- **Description**: `AgentManager` selects among `BaseAgent` instances by index or id. Built-in agents: `AgentHoliday` ("Angel Holiday"), `Diana`, `Wednesday`. `AgentHoliday` combines `rqark-core` prompts/tools with app prompts (`StatePrompt`, `MemoryPrompt`) and tools (`MemorySave`, `MemorySearch`); `Diana` and `Wednesday` use `rqark-core` prompts/tools only. `BaseAgent.to_dict()` serializes agents for cloud storage.
- **Technologies**: `rqark_core.prompts`, `rqark_core.tools`.
- **Deployment**: In-process; agent definitions can be loaded from local YAML files or `rqark-data-cloud`.

### 3.5 Config subsystem (config/manager.py, config/default.py, config/dir_cache.py)

- **Description**: `ConfigManager` reads `cloud.yml` (`enabled`, `url`, `api_key`), loads agents (cloud list or `agents/*.yml`), providers (`providers.yml` or cloud list), the per-`source` default agent (`agent-defaults/{source}`, `set_default_agent()`, `clear_default_agent()`), and builds the `SopManager`. `DirCache` maps a SHA-256 cwd hash (first 12 chars) to recently used session ids stored in `dir_caches.json`.
- **Technologies**: PyYAML (`IoHelper`), httpx, `asyncio.gather` for parallel catalog loading.
- **Deployment**: In-process; config directory is caller-provided.

### 3.6 Cloud client (cloud/client.py, cloud/chat.py)

- **Description**: `RQArkDataCloudClient` is the async HTTP client for `rqark-data-cloud` `/api`: users, agents, providers, sessions (+ messages), projects, memory (list/get/create/pin/delete/search/prompt), memory state (get/set/delete with optimistic `version`), SOPs, tasks (+ runs), todos, `agent-defaults`, `user-config`. Sends `Authorization: Bearer <api_key>`, optionally refreshes once on 401 via `on_unauthorized`. Errors surface as `DataCloudError` with codes such as `NOT_CONFIGURED`, `REQUEST_FAILED`, `INVALID_RESPONSE`, `STATE_CONFLICT`, or server error codes. `CloudAgentCore` proxies model calls to `{api_url}/chat/{provider_id}` with the data cloud token; providers must carry an `id`.
- **Technologies**: httpx (client), httpx2 + certifi TLS context (chat proxy), OpenAI `AsyncOpenAI` SDK.
- **Deployment**: In-process client; talks to an externally hosted `rqark-data-cloud`.

### 3.7 Compaction subsystem (compact/*)

- **Description**: Detects context-overflow errors (`is_context_overflow`, broad pattern list with rate-limit/quota exclusions), trims history (`compact_messages`, `trim_tail`) and asks the current provider for a summary (`Compactor.get_summary`) using the `CompactContext` prompt; the resulting `SummaryMessage` is appended to session history.
- **Technologies**: regex matching, `rqark-core` core chat, OpenAI `BadRequestError`.
- **Deployment**: In-process.

### 3.8 Memory subsystem (memory/*, prompts/memory.py, prompts/state.py, prompts/memory_writer.py, tools/memory_*.py)

- **Description**: `TurnMemoryWriter` runs one model call per finished turn to produce JSON containing an updated state board, events and facts; it writes the state (with optimistic-lock retry on `STATE_CONFLICT`) and appends event/fact rows to the data cloud memory log. `MemorySettings` reads per-account switches `memory.event_log` and `memory.state_update` from `user-config` on every turn. `MemoryPrompt` and `StatePrompt` inject the agent's memory facts and current state board into the system prompt (cached per turn in `extras`). Tools: `memory_save` (append-only fact) and `memory_search` (keyword/query/window search).
- **Technologies**: `rqark-core` `BasePrompt`/`BaseTool`, data cloud memory APIs, `asyncio.timeout`.
- **Deployment**: In-process; requires a configured data cloud for prompt/state/log access.

### 3.9 Skills subsystem (skills/*, tools/skill.py, prompts/skills.py)

- **Description**: `SkillLoader` scans a root directory for subdirectories each containing `SKILL.md` with YAML frontmatter (`name` must match directory name, optional `description`, `when_to_use`). `parse_frontmatter`, `scan` (with mtime/size cache) and `read_body` are exported. `SkillsPrompt` lists skills in the prompt; the `skill` tool returns the body (truncated at 16000 chars) and the skill directory.
- **Technologies**: PyYAML frontmatter parsing, filesystem source (`FilesystemSource`) behind a `SkillSource` protocol.
- **Deployment**: In-process; default config location is `<config_path>/skills`.

### 3.10 SOP subsystem (sop/*)

- **Description**: `SopManager` manages SOP markdown documents by slug, with local `<config_path>/sop/*.md` and cloud (`/api/sops`) backends; cloud is used for writes when a cloud client exists, and local files override cloud entries in listings. `expand`/`parse` support `/slug args` command expansion. Limits: slug pattern `^[a-z0-9][a-z0-9-]{0,63}$`, content max 2000 chars.
- **Technologies**: filesystem markdown, `RQArkDataCloudClient`.
- **Deployment**: In-process.

### 3.11 Todos and Tasks tools (tools/todo.py, tools/task.py)

- **Description**: `todo` tool (actions create/list/update/delete) and `task` tool (actions create/list/update/delete/run_now; schedules `at`, `every`, `cron`). Both operate on data cloud endpoints through the client in `ToolContext.extras`. During a task run (`task_origin` flag) the `task` tool only permits `list`.
- **Technologies**: `rqark-core` `BaseTool`, `ToolContext.extras`, data cloud APIs.
- **Deployment**: In-process tool implementations executed by `rqark-core`.

## 4. Data Stores

- **Local filesystem configuration** (caller-provided config directory):
  - `cloud.yml` — `enabled`, `url`, `api_key`.
  - `agents/*.yml` — local agent definitions.
  - `providers.yml` — local provider list.
  - `sop/*.md` — local SOP documents.
  - `skills/<name>/SKILL.md` — local skills.
  - `dir_caches.json` — cwd hash → session id list (`DirCache`).
- **Session transcripts**:
  - `JSONLStorage` — one `<session_uuid>.jsonl` file per session (first line metadata, subsequent lines messages), default example path `./.sessions`.
  - `CloudStorage` — sessions (`/api/sessions`) and messages (`/api/sessions/{id}/messages`) in `rqark-data-cloud`.
- **rqark-data-cloud** (remote, owned by the data layer): users, agents, providers, projects, sessions, memory rows and per-agent memory state, SOPs, tasks and task runs, todos, user-config, agent-defaults.
- **LLM provider state**: none stored locally; model context lives in `Session.history` / cloud sessions.

## 5. External Integrations / APIs

- **rqark-data-cloud REST API** (`{url}/api`): `users/me`, `agents`, `providers`, `sessions`, `sessions/{id}/messages`, `projects`, `memory`, `memory/{id}`, `memory/search`, `memory/prompt`, `memory/state`, `sops`, `tasks`, `tasks/{id}/runs`, `todos`, `agent-defaults`, `user-config`, and the chat proxy `chat/{provider_id}`.
- **OpenAI-compatible LLM providers**: direct calls via `rqark-core` `AgentCore`, or proxied through the data cloud `/api/chat/{provider_id}` when a cloud client is configured.
- **rqark-core**: stateless agent engine, prompts, tools (`ReadFile`, `WriteFile`, `EditFile`, `Exec`, `Grep`, `ListDir`, `WebFetch`, `WebSearch`, `PlanUpdate`, `SubAgent`, `ConvertDocument`, `GitHub`, `Gitea`, `GitLab`, etc.), chat/prompt/tool types.
- **GitHub / Gitea / GitLab tools**: surfaced from `rqark-core` and registerable through `ConfigManager.TOOLS` (`register_tool`).
- **PyPI / Gitea PyPI**: package distribution targets.

## 6. Deployment & Infrastructure

- **Distribution**: Python package `rqark-app`, built with `hatchling`, published to PyPI and a Gitea PyPI registry. Installed via `uv add rqark-app` or `pip install rqark-app`. Requires Python `>=3.14`.
- **Cloud provider / hosting**: Not applicable to this library; hosted workloads live in other repositories (`rqark-data-cloud`, `rqark-agent-cloud`, `rqark-task`). Cloud provider for those services: TBD.
- **CI/CD**: Gitea Actions workflows in `.gitea/workflows/`:
  - `pypi.yaml` — on `v*` tags or manual dispatch: checkout, install uv, Python 3.14, `uv build`, publish to Gitea PyPI.
  - `pypi-hub.yaml` — on `v*` tags or manual dispatch: checkout, install uv, Python 3.14, `uv build`, publish to PyPI Hub with `PYPI_API_TOKEN`.
  - No CI test workflow exists; checks are run locally before pushing (per `CONTRIBUTING.md`).
- **Monitoring**: No built-in monitoring in this repository; logging via Python `logging` module. External monitoring: TBD.

## 7. Security Considerations

- **Authentication**: Data cloud requests use an `Authorization: Bearer <api_key>` header from `cloud.yml`. The chat proxy uses an httpx2 auth flow (`RefreshingAuth`) that repeats a request once after the 401 hook refreshes the token. Provider API keys are held locally in `providers.yml` in direct mode; in cloud mode provider keys stay in the data cloud and are addressed by provider id.
- **Authorization**: Delegated to `rqark-data-cloud` (accounts are the identity source of the system). The `task` tool restricts actions to `list` when `task_origin` is set during a task run. SOP slugs are validated by pattern; skill names must match directory names.
- **Data encryption**: HTTPS/TLS for data cloud and provider calls; the chat proxy builds an SSL context from the `certifi` CA bundle. At-rest encryption: TBD (owned by `rqark-data-cloud`).
- **Key security practices**: `.sessions` and `.rqark` are ignored by git; secrets in CI are passed through repository secrets (`REGISTRY_USERNAME`, `REGISTRY_PASSWORD`, `PYPI_API_TOKEN`); optimistic locking (`version`) protects concurrent state-board writes; access tokens are read fresh from the client config on each retry.
- **Environment switches**: `RQARK_MEMORY_AUTO_WRITE` (default on; `0/false/no/off` disables) and per-account `memory.event_log` / `memory.state_update` setting keys.
- **Static safety**: `py.typed` marker, strict type checking with ty/pyright/mypy targeting Python 3.14.

## 8. Development & Testing Environment

- **Local setup**:
  - Python 3.14 (`.python-version`, `requires-python = ">=3.14"`).
  - `uv` for environment and dependency management (`uv sync`, `uv run ...`); `uv.lock` is committed.
  - Runtime dependencies: `certifi`, `httpx`, `httpx2`, `pyyaml`, `rqark-core`.
  - Dev dependency group: `mypy`, `pyright`, `pytest`, `pytest-asyncio`, `ruff`, `ty`.
- **Code quality tools**:
  - `ruff` — lint (`E`, `F`, `I`, `N`, `W`, `E501` ignored; line length 240) and format (single quotes), target `py314`. Primary commands per `AGENTS.md`: `uv run ruff check --fix` and `uv run ty check --fix`, with `uv run pyright` / `uv run mypy` as secondary checks.
  - `ty` — type checker (tests excluded), `python-platform = "all"`.
  - Project rule: no code comments (per `AGENTS.md`).
- **Testing**:
  - `pytest` with `pytest-asyncio` (`asyncio_mode = "auto"`), `testpaths = ["tests"]`.
  - Test modules cover app chat/retry/compaction, provider manager, agent manager, JSONL storage, cloud client/storage/chat, memory tools/writer/prompt, skills, SOP, todos, tasks, dir cache, lazy imports, image messages, message ids, state prompt, summary, config agents, turn memory.
  - No CI test workflow; run `uv run pytest` locally.
- **Examples**: `example/base.py`, `example/storage.py`, `example/compact.py` demonstrate direct-provider and JSONL usage (local model endpoint on `127.0.0.1:8080` / Ollama `127.0.0.1:11434`).

## 9. Future Considerations / Roadmap

No roadmap file exists in the repository. Observable directions from the code and docs:

- Further cloud-first features around `rqark-data-cloud` (agent defaults per `source`, user-config switches, memory state board).
- Continued alignment with ecosystem repositories (`rqark-core`, `rqark-data-cloud`, `rqark-tui`, `rqark-cloud-web-ui`, `rqark-task`, `rqark-agent-cloud`).
- Versioning per `CONTRIBUTING.md`: Semantic Versioning.
- Explicit roadmap: TBD.

## 10. Project Identification

- **Project Name**: rqark-app
- **Primary Contact / Team**: RedQueenArk (author field in `pyproject.toml`); maintainer contact: TBD
- **License**: MIT

## 11. Glossary / Acronyms

- **rqark**: Red Queen Ark — the project ecosystem name.
- **rqark-core**: Stateless AI engine library providing `AgentCore`, prompts, tools and unified agent events.
- **rqark-app**: This repository — stateful engine layer (sessions, providers, agents, memory, config) on top of `rqark-core`.
- **rqark-data-cloud**: Data layer service (API + DB) and system source of identity/accounts.
- **AgentCore**: `rqark-core` stateless conversation engine; one is created per turn by `AgentApp`.
- **CloudAgentCore**: `AgentCore` subclass that proxies provider calls through the data cloud chat endpoint.
- **Session**: Stored conversation (uuid, title, agent_id, provider_name, plan_items, history).
- **SummaryMessage**: Compaction summary message stored in session history; splits history into chunks.
- **Chunk (history)**: Segment of session history delimited by `SummaryMessage` entries.
- **Provider / ProviderManager**: LLM provider config and the manager that orders by priority and rotates after 3 consecutive failures.
- **SOP**: Standard Operating Procedure document (markdown, slug-addressed, local or cloud).
- **Skill**: A directory with `SKILL.md` (YAML frontmatter) loaded by `SkillLoader`.
- **State board**: Per-agent markdown snapshot of current situation, rewritten by `TurnMemoryWriter`.
- **Memory log**: Append-only rows (kind `event` or `fact`) stored in the data cloud per agent.
- **source**: Identifier of the client/application origin attached to sessions, memory rows and agent defaults.
- **agent-defaults**: Per-`source` default agent mapping stored in the data cloud.
- **user-config**: Account-level settings key/value store in the data cloud (e.g., `memory.event_log`, `memory.state_update`).
- **Turn**: One user message and the agent's full response (possibly with tool calls).
- **PlanItem**: Task plan entry (`id`, `content`, `status`) managed by `plan_update` and persisted on the session.
- **Compaction**: Replacing long history with a model-generated summary after a context-overflow error.
- **DataCloudError**: Exception raised by `RQArkDataCloudClient` with `status_code`, `code`, `message`.
- **DirCache**: Local JSON cache mapping a hashed working directory to its session ids.
- **TBD**: To be determined.
