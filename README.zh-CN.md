<p align="center">
  <img src="front/web/public/favicon.svg" alt="翼枢 WingDesk 标志" width="88" height="88" />
</p>

<h1 align="center">翼枢 · WingDesk</h1>

<p align="center">
  <strong>能真正办理订票和退改签的航空客服 Agent</strong><br />
  模型负责理解，每一次写入都由用户确认、由代码校验。
</p>

<p align="center">
  <img src="docs/badges/langgraph.svg" alt="LangGraph" height="28" />
  <img src="docs/badges/mcp.svg" alt="MCP 工具" height="28" />
  <img src="docs/badges/rag.svg" alt="RAG 与缓存" height="28" />
  <img src="docs/badges/vue.svg" alt="Vue 3" height="28" />
</p>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>
<p align="center"><a href="https://github.com/qingyg086/wingdesk/releases/tag/v0.2.0">v0.2.0</a> · <a href="LICENSE">MIT License</a></p>

<p align="center">
  <img src="docs/demo/flight-and-policy.gif" alt="选择京沪航班、查询中转要求、试算两人的行李与保险费用" width="860" />
</p>
<p align="center">
  <a href="#一键演示">一键演示</a> · <a href="https://github.com/qingyg086/wingdesk/releases/download/v0.2.0/WingDesk-v0.2.0.mp4">下载新版演示（20 秒）</a> · <a href="docs/demo/wingdesk-demo.mp4">订票与退票演示（67 秒）</a> · <a href="#关键设计">关键设计</a> · <a href="#架构">架构</a>
</p>

同一条“北京到上海”的请求，可能对应四种起降机场组合。翼枢让旅客先比较价格和时刻，再在确认卡上核对实际机场、航班和费用。聊天助手与航班看板共享库存，政策指南与客服引用同一套条款。

演示模式使用预设回复，工具、数据库和业务规则照常运行。所有航班与交易均为模拟数据。

## 国内航班

国内模拟时刻表覆盖 **36 座城市、39 座机场、318 条单向航线、420 个航班号**。原有美国航线仍可查询。登录后点右上角「国内航班」，按起飞时间、票价或飞行时长排序。选定航班后，聊天助手会查库存并生成确认卡，确认后才写入订单。

![国内直飞航班看板](docs/domestic-flights.png)

可以先问「明天北京到上海有哪些直飞航班」，再说「帮我订第二班经济舱」。指定机场可以问「后天首都到虹桥有哪些航班」。国内航班采用北京时间，票价统一为美元。航班、机型和航站楼均为模拟数据。已有数据库的更新方式见[航线数据说明](data/airline/README.md)。

## 政策指南与费用试算

登录后打开「政策指南」，可以按主题或关键词查阅 29 份模拟政策中的 119 个小节。试着搜索「中转」查看同机场衔接与行李直挂，再问客服「中转行李需要重新托运吗？」核对引用的小节。指南与检索系统读取[同一套政策原文](data/airline/policy)。

| 查阅条款 | 试算附加费 |
| --- | --- |
| ![搜索中转条款](docs/policy-guide.png) | ![两人托运与保险试算](docs/fee-estimate.png) |

「行李与保险试算」使用下单时的计费函数。普通会员为两人订经济舱，合计托运三件并购买保险，超额行李费为 35 美元，保险费为 36 美元，共 71 美元。试算不含票价，不会产生订单。演示聊天只支持本人单人订票。

<details>
<summary>展开查看订票、退票和政策引用的完整流程</summary>

![旅客确认订票，后端拒绝不符合条件的退款](docs/demo/wingdesk-demo.gif)

| 首页 | 下单前核对 |
|---|---|
| <img src="docs/demo/home.png" alt="首页，包含推荐体验和四类服务入口" /> | <img src="docs/demo/confirmation.png" alt="订票确认卡片，列出航班、乘客、行李和支付明细" /> |
| **违规退票被后端拒绝** | **政策回答附原文和出处** |
| <img src="docs/demo/refund-refused.png" alt="用户确认后，后端仍拒绝不符合条件的退票" /> | <img src="docs/demo/policy.png" alt="政策问答展示条款原文和出处" /> |

</details>

## 一键演示

只需要 Docker，不需要 API Key：

```bash
git clone https://github.com/qingyg086/wingdesk.git && cd wingdesk
docker compose -f docker-compose.demo.yml up --build
```

首次构建需要下载镜像和依赖。日志出现 `Application startup complete` 后，打开 [localhost:8080](http://localhost:8080)，演示账号已填好，点「登录」即可。

1. 打开「国内航班」，选择北京到上海，按价格排序。点击「选这班」会发起订票请求，核对卡片后才会写入订单。
2. 在新会话里问「明天北京到上海有哪些直飞航班？」再说「帮我订第二班经济舱」，核对卡片上的机场和时间。
3. 打开「政策指南」搜索「中转」，再问「中转行李可以直挂吗？」比较回答和引用的原文。
4. 选择首页的「违规退票会被拒绝」，查看确认之后后端如何校验退票资格。

**演示模式里的模型回复是预设的，没有调用大模型。** 它只替换了大模型和向量检索，LangGraph 编排、MCP 工具、确认卡片、MySQL 事务和业务规则校验都是正式代码。支持查航班、订票、查订单、退票、政策问答和转人工，长期记忆、政策缓存和 Neo4j 航线图未启用。

- 重置数据：`docker compose -f docker-compose.demo.yml down -v`
- 端口被占用：在启动命令前加 `WINGDESK_PORT=8090`
- 依赖下载慢：在启动命令前加 `PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple NPM_REGISTRY=https://registry.npmmirror.com`
- 演示账号公开且只监听本机，不要部署到公网。

## 架构

```mermaid
flowchart TB
    U["前端（Vue 3）"] -- "SSE 流式输出" --> API["FastAPI /api/chat"]
    U --> READ["登录后只读查询"]
    READ --> BOARD["航班看板"] --> MY
    READ --> GUIDE["政策指南与费用试算"]
    GUIDE --> DOCS["政策原文与计费规则"]
    API --> AUTH["Session + MySQL GET_LOCK"]
    AUTH --> SC{"政策缓存<br/>（默认精确匹配）"}
    SC -- "命中" --> API
    SC -- "未命中" --> O

    subgraph G["LangGraph 状态图 + checkpointer"]
        O["总控路由<br/>结构化输出"]
        O --> FS["航班查询"]
        O --> BK["订票"]
        O --> RS["订单管理"]
        O --> CR["退票补偿"]
        O --> PO["政策咨询"]
        O --> HH["转人工"]
        BK & RS & CR -. "写工具" .-> HITL["interrupt()<br/>确认卡片"]
    end

    FS & BK & RS & CR --> MCP["MCP Server（stdio）<br/>14 个航空工具"]
    MCP --> MY[("MySQL<br/>用户 / 航班 / 订单")]
    FS --> NEO[("Neo4j<br/>航线图")]
    PO --> MVP[("Milvus<br/>政策知识库")]
    API --> RD[("Redis<br/>短期记忆")]
    API --> MVL[("Milvus<br/>长期偏好记忆")]
    G --> SQ[("SQLite<br/>会话 checkpoint")]
```

| 层 | 技术 | 作用 |
|---|---|---|
| Agent | LangGraph、LangChain | 总控路由 + 5 个专业 ReAct Agent + 转人工；checkpointer 负责多轮状态和暂停 / 恢复 |
| 会话状态 | SQLite、`AsyncSqliteSaver` | 保存对话历史和待确认操作，后端重启后按原会话继续 |
| 工具 | MCP（FastMCP、`langchain-mcp-adapters`） | 14 个航空工具封装成独立服务；全应用共享一个长连接会话 |
| 业务数据 | MySQL 8 | 写操作全部走事务 + 行锁（`SELECT … FOR UPDATE`） |
| 航线图 | Neo4j | 机场和航班建成图；参数化 Cypher 查 1–3 段航线 |
| 向量库 | Milvus 2.5 | 政策 RAG、政策缓存（默认精确匹配）、用户长期偏好 |
| 短期记忆 | Redis | 最近几轮对话存成 List，原子写入 |
| 大模型 | 通义千问 `qwen-flash`（总控）、`qwen-plus`（专业 Agent）、`text-embedding-v2` | 总控用更快的模型；专业 Agent 保留原模型 |
| 接口 / 前端 | FastAPI、SSE、Vue 3 + TypeScript + Vite | 真流式输出、实时显示路由轨迹、确认卡片；模型输出渲染前用 DOMPurify 消毒 |

### Agent 分工与最小权限

| Agent | 职责 | 工具 |
|---|---|---|
| 总控路由 | 识别意图并路由（粘性路由：进行中的任务继续交给当前 Agent） | 无 |
| 航班查询 | 机场、直飞和中转航班、航线 | 只读 |
| 订票 | 订新票 | 查询、用户信息、`calculate`、`book_reservation` |
| 订单管理 | 查订单；改航班、舱位、行李、乘客 | 只读 + `update_reservation_* / send_certificate` |
| 退票补偿 | 退票、补偿 | 只读 + `cancel_reservation`、`send_certificate` |
| 政策咨询 | 用 RAG 回答政策问题 | Milvus 检索 |
| 转人工 | 转接人工客服 | `transfer_to_human_agents` |

每个专业 Agent 只拿到自己需要的工具和政策条款。只读 Agent 根本拿不到写工具。

## 关键设计

六类写操作都需要旅客确认。服务端根据登录会话校验订单归属，按航班和订单记录核对资格。业务变更与操作回执在同一事务提交，同一个操作编号重试时返回原回执。

| 问题 | 做法 | 代码 | 测试 |
|---|---|---|---|
| 北京跨日航班的库存日期 | 按出发地日历查票，按统一时钟比较实际起降时间 | [timetable.py](agent/core/timetable.py) | [test_domestic.py](agent/tests/test_domestic.py) |
| 政策更新后仍答旧条款 | 检索索引和问答缓存按内容版本隔离，测试核对预置答案与原文 | [cache.py](app/infra/cache.py) | [test_policy_library.py](agent/tests/test_policy_library.py) |
| 页面试算与订单收费不一致 | 试算和下单共用免费额度与附加费函数 | [policies.py](app/router/policies.py) | [test_policy_library.py](agent/tests/test_policy_library.py) |
| 模型未经同意就下单 | 写工具统一用 `interrupt()` 暂停，恢复时核对操作编号和卡片参数 | [hitl.py](agent/agents/hitl.py) | [test_graph.py](agent/tests/test_graph.py) |
| 模型误判退改资格 | 行程衔接、改签、退票和补偿规则由后端校验，每个订单最多补偿一次 | [policy_rules.py](agent/core/policy_rules.py) | [test_policy_enforcement.py](agent/tests/test_policy_enforcement.py) |
| 重复点击或断线后重复下单 | 操作编号唯一，回执与业务变更在同一个 InnoDB 事务内提交 | [mysql_backend.py](agent/backends/mysql_backend.py) | [test_operations.py](agent/tests/test_operations.py) |
| 两人抢最后一个座位 | 行锁（`SELECT … FOR UPDATE`） | [mysql_backend.py](agent/backends/mysql_backend.py) | [test_operations.py](agent/tests/test_operations.py) |
| 越权访问他人订单 | 服务端注入身份，拒收客户端传入的用户编号，MCP 工具校验订单归属 | [airline_server.py](agent/mcp_servers/airline_server.py) | [test_mcp_server.py](agent/tests/test_mcp_server.py) |
| MCP 子进程崩溃 | 健康检查与自动重连。只读调用重试一次，写操作不自动重试 | [mcp_manager.py](agent/core/mcp/mcp_manager.py) | [test_mcp_resilience.py](agent/tests/test_mcp_resilience.py) |
| 政策回答编造内容 | 模型只选择依据，程序展示条款原文 | [policy.py](agent/agents/policy.py) | [test_policy_agent.py](agent/tests/test_policy_agent.py) |

同一会话通过进程内锁与 MySQL 命名锁串行执行。浏览器断开后，后台任务持锁至本轮结束。删除会话会清理对话、待确认卡片与短期缓存，保留已办理的订单和回执。

[接口和部署边界](docs/operations.md) · [追踪与排障](eval/OBSERVABILITY.md) · [工程测试](eval/README.md)

## 完整部署

以下步骤接入真实模型和全部服务。

### 环境要求

- Python 3.11、Node.js 20.19+ 或 22.12+、Docker
- 阿里云百炼（DashScope）API Key

### 1. 启动基础服务

先设置环境变量 MYSQL_PASSWORD 和 NEO4J_PASSWORD。已有服务可跳过相应命令。

```bash
docker run -d --name redis  -p 127.0.0.1:6379:6379 redis:7
docker run -d --name mysql8 -p 127.0.0.1:3306:3306 -e MYSQL_ROOT_PASSWORD="$MYSQL_PASSWORD" mysql:8.0
docker run -d --name neo4j  -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 -e NEO4J_AUTH=neo4j/"$NEO4J_PASSWORD" neo4j:5

# Milvus 使用独立命名卷。在 up 前加 --profile ui 可启用 localhost:8001 上的 Attu。
docker compose -f deploy/milvus/docker-compose.yml up -d --wait
```

### 2. Python 环境与配置

```bash
conda create -n wingdesk python=3.11 -y && conda activate wingdesk
pip install -r requirements.txt

test -f agent/.env || cp agent/.env.example agent/.env
```

在 agent/.env 填写 DASHSCOPE_API_KEY、MYSQL_PASSWORD 和 NEO4J_PASSWORD。首次初始化使用空库 MYSQL_DATABASE=wingdesk 和新会话文件 CHECKPOINT_DB_PATH=data/runtime/wingdesk.sqlite3。本地 HTTP 开发可设 WINGDESK_LOCAL_HTTP=1，HTTPS 部署设为 0。请先阅读[升级说明](docs/operations.md)。

### 3. 初始化独立数据并设置旅客密码

```bash
python agent/database/demo_data.py rebase
python agent/manage_account.py river
python agent/database/import_airline_graph.py
python agent/database/import_airline_policy.py
python app/preload_cache.py
```

两名虚构旅客 river、sky 默认均无法登录。以上命令为 river 交互设置密码。按需对 sky 单独执行。只需初始化一次，后续由 live 模式自动补齐航班。数据描述见 [data/airline](data/airline/README.md)。

### 4. 分别启动前后端

```bash
uvicorn app_main:app --app-dir app --host 127.0.0.1 --port 5000
```

```bash
cd front/web && npm ci && npm run dev
```

在 [本地页面](http://localhost:5173) 登录后，试试「查看我的订单」或「后天从纽约飞西雅图有哪些航班」。终端入口为 `python agent/main.py --user river`，同样需要密码。

## 运行边界

支付、补偿与人工转接尚未对接外部供应商。政策检索默认使用 BM25、向量召回、RRF 与重排，缓存只做精确匹配。会话状态保存在本地 SQLite，多主机运行前需要共享 checkpoint 存储。所有演示条款均为虚构。

## 致谢

航空工具接口和部分业务规则参考了 [τ-bench](https://github.com/sierra-research/tau-bench) 的 airline 场景（MIT 许可证）。许可声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 开源许可

WingDesk 采用 [MIT 许可证](LICENSE)。第三方依赖遵循各自的许可证。
