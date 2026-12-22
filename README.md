<p align="center">
  <img src="front/web/public/favicon.svg" alt="WingDesk logo" width="88" height="88" />
</p>

<h1 align="center">WingDesk · 翼枢</h1>

<p align="center">
  <strong>Multi-Agent Airline Customer Service</strong><br />
  From finding a flight to changing a reservation, every step stays in your hands.
</p>

<p align="center">
  <img src="docs/badges/langgraph.svg" alt="LangGraph" height="28" />
  <img src="docs/badges/mcp.svg" alt="MCP tools" height="28" />
  <img src="docs/badges/rag.svg" alt="RAG and cache" height="28" />
  <img src="docs/badges/vue.svg" alt="Vue 3" height="28" />
</p>

<p align="center"><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>
<p align="center"><a href="https://github.com/qingyg086/wingdesk/releases/tag/v0.1.0">v0.1.0</a> · <a href="LICENSE">MIT License</a></p>

WingDesk is a multi-agent customer service system for an airline. Users can search flights, book tickets, change or cancel reservations, ask about baggage and refund policies, and request compensation, all in natural language.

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

## Identity and reliable writes

FastAPI resolves the passenger from a revocable session. A MySQL named lock serializes turns of the same conversation. Six write tools require a confirmation card. The graph resumes the matching interrupt and verifies its arguments. The backend checks itinerary, change, cancellation and compensation rules against order and flight records, so a wrong model decision cannot bypass them. Each operation ID, request digest and outcome is stored in the same transaction as the business changes.

Use the trash icon in the sidebar to permanently delete a conversation, its pending confirmations and short-term cache. Completed bookings and transaction receipts are preserved.

Read [the API and deployment guide](docs/operations.md), [tracing notes](eval/OBSERVABILITY.md) and [test guide](eval/README.md).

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

## Quick start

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
