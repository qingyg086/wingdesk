<p align="center">
  <img src="front/web/public/favicon.svg" alt="WingDesk logo" width="88" height="88" />
</p>

<h1 align="center">WingDesk · 翼枢</h1>

<p align="center">
  <strong>An airline support agent that can safely book, change and cancel</strong><br />
  The model understands the request. Users confirm every write, and code checks it.
</p>

<p align="center">
  <img src="docs/badges/langgraph.svg" alt="LangGraph" height="28" />
  <img src="docs/badges/mcp.svg" alt="MCP tools" height="28" />
  <img src="docs/badges/rag.svg" alt="RAG and cache" height="28" />
  <img src="docs/badges/vue.svg" alt="Vue 3" height="28" />
</p>

<p align="center"><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>
<p align="center"><a href="https://github.com/qingyg086/wingdesk/releases/tag/v0.1.0">v0.1.0</a> · <a href="LICENSE">MIT License</a></p>

<p align="center">
  <img src="docs/demo/wingdesk-demo.gif" alt="A booking completes after the user reviews the confirmation card, then the backend refuses an ineligible refund" width="860" />
</p>
<p align="center">
  <a href="docs/demo/wingdesk-demo.mp4">Watch the full video (67 s)</a> · <a href="#one-command-demo">Run the demo</a> · <a href="#key-design-decisions">Key design decisions</a> · <a href="#architecture">Architecture</a>
</p>
<p align="center"><sub>Recorded in demo mode: model replies are scripted, while tools, database and rule checks are real.</sub></p>

Letting an LLM look things up is easy. Letting it change orders and balances is not: it can misread the user, invent arguments, or book twice after a dropped connection. WingDesk works through these problems in a complete airline support scenario. Users search flights, book, change, cancel, ask about policies and request compensation in natural language, and the system guarantees that:

- **Nothing is written without confirmation.** All six write tools pause the graph and show a card with the real arguments.
- **A wrong model decision cannot break the rules.** The backend checks itinerary, change, refund and compensation rules against order and flight records.
- **Submitting twice does not execute twice.** The business change and its receipt commit in one transaction, and a replay returns the original result.
- **Users only reach their own data.** Identity comes from the server session, and each agent holds only the tools it needs.

## Domestic flight board

The simulated mainland China network covers **36 cities, 39 airports, 318 directional airport pairs and 420 flight numbers** alongside the existing US network. Open **国内航班** after signing in to compare flights by departure time, price or duration. Choosing a flight sends a booking request to chat. The passenger reviews the confirmation card before the order is placed.

![Domestic flight board](docs/domestic-flights.png)

China services use Beijing time. All fares are in USD. Schedules, equipment, terminals and inventory are simulated. See the [schedule and upgrade notes](data/airline/README.md).

## Policy guide and fee estimates

Open **政策指南** to search 119 sections across 29 simulated policy documents. Search for 中转 (connections) and compare the results with the sections cited by the chat assistant. Both use the [same Markdown documents](data/airline/policy).

| Policy search | Baggage and insurance estimate |
| --- | --- |
| ![Connection rules](docs/policy-guide.png) | ![Fee estimate for two passengers](docs/fee-estimate.png) |

The estimator shares the booking service’s fee calculations. Two economy passengers booked by a regular member with three checked bags and insurance owe an extra USD 71, excluding airfare. Estimates do not place orders. Scripted chat supports single-passenger bookings only.

## Screenshots

| Home | Review before booking |
|---|---|
| <img src="docs/demo/home.png" alt="Home page with suggested demo steps and four services" /> | <img src="docs/demo/confirmation.png" alt="Booking confirmation card with flight, passenger, baggage and payment details" /> |
| **Ineligible refund refused by the backend** | **Policy answers quote the source** |
| <img src="docs/demo/refund-refused.png" alt="The backend refuses an ineligible refund even after the user confirms" /> | <img src="docs/demo/policy.png" alt="Policy answer showing the original clauses and their source" /> |

## One-command demo

Docker is the only requirement. No API key is needed.

```bash
git clone https://github.com/qingyg086/wingdesk.git && cd wingdesk
docker compose -f docker-compose.demo.yml up --build
```

The first build downloads images and dependencies. When the log shows `Application startup complete`, open [localhost:8080](http://localhost:8080) and sign in with the prefilled demo account. The interface is in Chinese. Start with the first two suggestions on the home page: book a ticket, then try a refund that breaks the rules.

**Model replies in the demo are scripted. No LLM is called.** Only the model and vector search are replaced. LangGraph orchestration, MCP tools, confirmation cards, MySQL transactions and business rule checks run the production code. The demo covers flight search, booking, orders, refunds, policy questions and handoff. Long-term memory, the policy cache and the Neo4j route graph are off.

- Reset the data: `docker compose -f docker-compose.demo.yml down -v`
- Port in use: prefix the start command with `WINGDESK_PORT=8090`
- The demo account is public and the service listens on localhost only. Do not deploy it publicly.

## Architecture

```mermaid
flowchart TB
    U["Web UI (Vue 3)"] -- "SSE streaming" --> API["FastAPI /api/chat"]
    API --> AUTH["Session + MySQL GET_LOCK"]
    AUTH --> SC{"Policy cache<br/>(exact match by default)"}
    SC -- "hit" --> API
    SC -- "miss" --> O

    subgraph G["LangGraph StateGraph + checkpointer"]
        O["Orchestrator<br/>structured-output routing"]
        O --> FS["Flight search"]
        O --> BK["Booking"]
        O --> RS["Reservation"]
        O --> CR["Cancel & refund"]
        O --> PO["Policy Q&A"]
        O --> HH["Human handoff"]
        BK & RS & CR -. "write tool" .-> HITL["interrupt()<br/>confirmation card"]
    end

    FS & BK & RS & CR --> MCP["MCP server (stdio)<br/>14 airline tools"]
    MCP --> MY[("MySQL<br/>users / flights / orders")]
    FS --> NEO[("Neo4j<br/>route graph")]
    PO --> MVP[("Milvus<br/>policy knowledge base")]
    API --> RD[("Redis<br/>short-term memory")]
    API --> MVL[("Milvus<br/>long-term preferences")]
    G --> SQ[("SQLite<br/>session checkpoints")]
```

| Layer | Tech | Role |
|---|---|---|
| Agent | LangGraph, LangChain | Orchestrator + 5 specialist ReAct agents + human handoff; checkpointer for multi-turn state and interrupt/resume |
| Session state | SQLite, `AsyncSqliteSaver` | Persists conversation history and pending confirmations across backend restarts |
| Tools | MCP (FastMCP, `langchain-mcp-adapters`) | 14 airline tools as a standalone server; one long-lived session shared by the whole app |
| Business data | MySQL 8 | every write runs in a transaction with row locks (`SELECT … FOR UPDATE`) |
| Route graph | Neo4j | Airports and flights as a graph; parameterized Cypher for 1–3 leg routes |
| Vector store | Milvus 2.5 | Policy RAG, policy cache (exact match by default), long-term user preferences |
| Short-term memory | Redis | Recent turns stored as a List, written atomically |
| LLM | Qwen `qwen-flash` (router), `qwen-plus` (specialists), `text-embedding-v2` | The router uses a faster model while specialist agents keep the existing one |
| API / UI | FastAPI, SSE, Vue 3 + TypeScript + Vite | Real token streaming, live routing trace, confirmation cards; model output sanitized with DOMPurify before rendering |

### Agents and least privilege

| Agent | Responsibility | Tools |
|---|---|---|
| Orchestrator | Classify intent and route (sticky: a task in progress stays with its agent) | none |
| Flight search | Airports, direct and one-stop flights, routes | read-only |
| Booking | New bookings | search, user details, `calculate`, `book_reservation` |
| Reservation | View orders; change flights, cabin, baggage, passengers | read + `update_reservation_* / send_certificate` |
| Cancel & refund | Cancellations and compensation | read + `cancel_reservation`, `send_certificate` |
| Policy Q&A | Policy questions via RAG | Milvus retrieval |
| Human handoff | Transfer to a human agent | `transfer_to_human_agents` |

Each specialist only gets the tools and the policy sections it needs. A read-only agent physically cannot call a write tool.

## Key design decisions

| Problem | Approach | Code | Tests |
|---|---|---|---|
| The model books without consent | Every write tool pauses with `interrupt()`. Resuming verifies the operation ID and card arguments | [hitl.py](agent/agents/hitl.py) | [test_graph.py](agent/tests/test_graph.py) |
| The model misjudges eligibility | The backend checks itinerary, change, refund and compensation rules, with at most one compensation per order | [policy_rules.py](agent/core/policy_rules.py) | [test_policy_enforcement.py](agent/tests/test_policy_enforcement.py) |
| Double clicks or dropped connections book twice | Unique operation IDs, with the receipt and business change in one InnoDB transaction | [mysql_backend.py](agent/backends/mysql_backend.py) | [test_operations.py](agent/tests/test_operations.py) |
| Two users race for the last seat | Row locks (`SELECT … FOR UPDATE`) | [mysql_backend.py](agent/backends/mysql_backend.py) | [test_operations.py](agent/tests/test_operations.py) |
| Access to another user's order | The server injects identity, client-supplied user IDs are rejected, and MCP tools check order ownership | [airline_server.py](agent/mcp_servers/airline_server.py) | [test_mcp_server.py](agent/tests/test_mcp_server.py) |
| The MCP subprocess crashes | Health checks and automatic reconnect. Reads are retried once, writes never automatically | [mcp_manager.py](agent/core/mcp/mcp_manager.py) | [test_mcp_resilience.py](agent/tests/test_mcp_resilience.py) |
| Made-up policy answers | The model only selects evidence, and the program shows the original clause | [policy.py](agent/agents/policy.py) | [test_policy_agent.py](agent/tests/test_policy_agent.py) |

An in-process lock and a MySQL named lock serialize turns of the same conversation. If the browser disconnects, the background task holds the lock until the turn ends. Deleting a conversation removes its messages, pending cards and short-term cache, and keeps completed bookings and receipts.

Read [the API and deployment guide](docs/operations.md), [tracing notes](eval/OBSERVABILITY.md) and [test guide](eval/README.md).

## Full setup

The steps below connect the real model and all services.

### Prerequisites

- Python 3.11, Node.js 20.19+ or 22.12+, Docker
- A DashScope (Alibaba Cloud Model Studio) API key

### 1. Start the infrastructure

Set MYSQL_PASSWORD and NEO4J_PASSWORD in the shell before creating the containers. Skip services already running.

```bash
docker run -d --name redis  -p 127.0.0.1:6379:6379 redis:7
docker run -d --name mysql8 -p 127.0.0.1:3306:3306 -e MYSQL_ROOT_PASSWORD="$MYSQL_PASSWORD" mysql:8.0
docker run -d --name neo4j  -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 -e NEO4J_AUTH=neo4j/"$NEO4J_PASSWORD" neo4j:5

# Milvus uses a new named volume. Add --profile ui before up for Attu on localhost:8001.
docker compose -f deploy/milvus/docker-compose.yml up -d --wait
```

### 2. Python environment and config

```bash
conda create -n wingdesk python=3.11 -y && conda activate wingdesk
pip install -r requirements.txt

test -f agent/.env || cp agent/.env.example agent/.env
```

Set DASHSCOPE_API_KEY, MYSQL_PASSWORD and NEO4J_PASSWORD in agent/.env. Use an empty MYSQL_DATABASE=wingdesk and a fresh CHECKPOINT_DB_PATH=data/runtime/wingdesk.sqlite3. Use WINGDESK_LOCAL_HTTP=1 only for local development and HTTPS with 0 in production. See [upgrade notes](docs/operations.md).

### 3. Initialize an empty database and provision a passenger

```bash
python agent/database/demo_data.py rebase
python agent/manage_account.py river
python agent/database/import_airline_graph.py
python agent/database/import_airline_policy.py
python app/preload_cache.py
```

Both fictional profiles (river and sky) start without credentials. The command above prompts for a password for river. Repeat for sky if needed. Live mode rolls the schedule forward automatically.

### 4. Run in separate terminals

```bash
uvicorn app_main:app --app-dir app --host 127.0.0.1 --port 5000
```

```bash
cd front/web && npm ci && npm run dev
```

Sign in at [localhost:5173](http://localhost:5173). Try “Show my reservations” or “Find flights from JFK to SEA in two days”. The CLI requires a password via `python agent/main.py --user river`.

## Scope

Payments, compensation and handoff are simulated. Retrieval uses BM25, dense vectors, reciprocal rank fusion and reranking. The cache defaults to exact matching. SQLite stores conversation checkpoints locally. Use shared checkpoint storage before scaling across hosts.

## Acknowledgements

The airline tool interface and parts of the business rules are adapted from the airline domain of [τ-bench](https://github.com/sierra-research/tau-bench) (MIT License). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

WingDesk is distributed under the [MIT License](LICENSE). Third-party dependencies retain their own licenses.
