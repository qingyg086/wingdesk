# 工程回归测试

业务与测试共用同一套 Agent、工具权限、人工确认和数据库写入逻辑。这里保留独立的政策检索、路由与回答边界用例。历史数据与当前演示条款不同，不沿用旧成绩。

## 后端

在隔离 MySQL 实例上执行。测试会重建 wingdesk_test 和 wingdesk_demo_test，请不要指向业务实例。设置 MYSQL_HOST、MYSQL_PORT、MYSQL_USER 和 MYSQL_PASSWORD，也可用 MYSQL_UNIX_SOCKET 指定本地套接字。测试使用固定业务时钟、脚本化模型、真实 MCP 子进程及临时 SQLite 文件。

```bash
python -m pytest agent/tests -q
python -m pytest agent/tests/test_identity.py agent/tests/test_operations.py -q
```

- [身份与接口](../agent/tests/test_identity.py)覆盖重放旧会话、账号停用、限流、跨用户访问以及从登录到订单回执的完整链路。
- [写操作](../agent/tests/test_operations.py)覆盖并发确认、断开连接后重放、回滚、抢最后一个座位和六类操作去重。
- [业务规则](../agent/tests/test_policy_enforcement.py)绕过模型直接提交写操作，覆盖行程、改签、退票和补偿资格，并核对被拒绝的请求没有改动数据。
- [会话删除](../agent/tests/test_session_delete.py)验证跨用户隔离、删除后重启、旧卡片失效及部分失败后的重试。需要本机 Redis 的 15 号测试库。
- [状态图](../agent/tests/test_graph.py)和[流式服务](../agent/tests/test_chat_service.py)覆盖重启恢复、过期卡片和客户端断线。
- [服务追踪说明](OBSERVABILITY.md)介绍如何按 trace_id 排查问题。

## 可选集成验证

真实 Milvus 集成需要单独的测试服务。以下首条命令使用临时索引，第二条仅在本地检查政策切分。

```bash
POLICY_INTEGRATION_TEST=1 python -m pytest agent/tests/test_policy_retrieval.py -q
python agent/database/import_airline_policy.py --dry-run
```

agent/scripts 下的模型和检索性能脚本会调用外部服务，可能产生费用。结果仅适用于当时使用的模型、语料与问题集。政策缓存默认精确匹配。没有经过新语料验证的语义阈值不应直接用于服务。
