# WingDesk 部署和故障处理

## 从已有安装切换

1. 暂停旧服务，保留原数据库和会话备份。新版本使用独立数据，不会自动迁入旧账户、订单或待确认请求。请勿把新服务指向旧数据库或旧 checkpoint。
2. 按[完整部署](../README.zh-CN.md#完整部署)配置 `agent/.env`。使用空的 `MYSQL_DATABASE=wingdesk`、`CHECKPOINT_DB_PATH=data/runtime/wingdesk.sqlite3` 和 `WINGDESK_CLOCK=live`。数据库名称只能使用字母、数字或下划线。任何已存在业务表的普通数据库都会拒绝初始化。
3. 运行一次 `python agent/database/demo_data.py rebase`。这一步包含建表和导入，不用先执行其他 MySQL 导入脚本。已有新库可用 `python agent/database/demo_data.py status` 查看航班覆盖范围，或运行 `roll` 补齐后续日期。测试库 `wingdesk_test` 和 `wingdesk_demo_test` 会被测试重建，不可存放业务数据。
4. 从可信终端执行 `python agent/manage_account.py river` 为已有旅客档案开通登录。按提示两次输入 15 至 128 字符的密码。其他账户需独立开通。再次执行可重置密码，`python agent/manage_account.py river --disable` 可停用。两者均撤销该用户全部现存登录。对外没有按用户 ID 认领旅客档案的接口。
5. 导入航线与政策，预热问答缓存，再启动 Web 服务。新图谱使用 `WingDeskAirport` 节点与 `WD_FLIGHT` 关系。导入脚本按机场代码和航班号合并记录。政策向量按语料版本建集合，问答缓存按政策原文和预置答案版本隔离，长期偏好单独保存。

### 更新政策

1. 编辑 data/airline/policy 下的 Markdown，保留引用中的小节名。同步更新受影响的预置答案、演示关键词映射和后端规则。政策文本本身不执行交易校验。
2. 运行 python agent/database/import_airline_policy.py --dry-run 检查切分。测试使用独立数据库，测试文件 agent/tests/test_policy_library.py 会核对主题映射、预置原文、收费与中转边界。
3. 完整开发环境依次运行 python agent/database/import_airline_policy.py 和 python app/preload_cache.py，核对导入条数和精确命中自检，再重启应用。两步均会调用已配置的模型服务。新版缓存使用 wingdesk_qa_v2_ 加内容摘要命名，旧集合保留，正常更新无需清库。
4. 一键演示环境只需重新构建演示容器。演示模式直接读取本地条款，使用内存检索。

### 升级已有的 wingdesk 数据库

退改和补偿校验新增 `flight_disruptions` 与 `compensations` 两张表。更新代码后，用有建表权限的账号运行一次 `python agent/database/demo_data.py roll` 补齐，可重复执行，原有数据不受影响。实时时钟模式下，后端启动后也会自动补齐。升级前尚未确认的退票和补偿卡片会失效，请重新发起。

## 网页与接口

前后端使用同一源。开发时由 Vite 将 `/api` 代理到本地 5000 端口。仅本机测试可用 `WINGDESK_LOCAL_HTTP=1`。正式环境设为 `0`，通过 HTTPS 提供静态网页和 API，关闭 SSE 代理缓冲，限制受信代理和允许访问的主机名。不要开启任意跨域，也不要在代理日志中记录密码、Cookie、请求正文或会话头。

浏览器对表内所有请求添加 `X-WingDesk: 1`。登录后由浏览器携带 HttpOnly、SameSite=Strict 会话 Cookie，HTTPS 模式使用 Secure 和 __Host- 前缀。对话、删除会话与退出请求还要将当前登录的 nonce 放进 `X-Session`。另一个标签页切换账户会使旧页面的 nonce 失效。

| 方法和路径 | 请求和返回 |
|---|---|
| POST /api/auth/login | JSON 包含 username、password。成功时轮换当前浏览器会话 |
| GET /api/auth/me | 获取当前旅客资料、会员等级和 nonce |
| POST /api/auth/logout | 撤销当前会话并清除 Cookie，返回 204 |
| GET /api/policies | 获取政策版本、主题、小节、正文及来源文件 |
| GET /api/policies/estimate | 传入 membership、cabin、passengers、bags、insured，试算普通托运行李与保险的美元金额，不写订单 |
| GET /api/flights/network | 返回国内通航城市和可售日期范围 |
| GET /api/flights | 按 origin、destination 和 date 查询国内直飞余座和票价 |
| POST /api/chat | JSON 包含 query 和 session_id。以 SSE 返回路由、内容、确认卡片、追踪编号 |
| DELETE /api/sessions/{session_id} | 删除当前旅客的指定会话，成功或已不存在均返回 204 |
| GET /api/operations/{operation_id} | 仅返回本人操作的 action、status 和原始 result。查不到或无权访问均为 404 |

会话空闲 30 分钟或登录满 8 小时失效。密码采用独立随机盐和 scrypt，数据库只存会话令牌的 SHA-256 摘要。每 10 分钟限制每个账号 8 次登录尝试、每个来源地址 40 次尝试，登录成功重置账号计数。认证失败返回 401，页面会话不匹配返回 403，字段错误返回 422，超过尝试限制返回 429。浏览器在当前标签页 sessionStorage 暂存会话，退出时清除。登录态变化不会撤销已经提交给后台执行的操作。

## 确认、重放与中断

首次发送消息可用 `{"query":"查看我的订单","session_id":"trip_01"}`。session_id 允许 1 到 80 位字母、数字、下划线和短横线。服务端根据登录身份隔离对话，拒绝请求体中的 user_id。

当 SSE 出现 confirm 事件，保留其中的 operation_id。点击确认时提交下面的请求，将编号替换成当前卡片原值。拒绝时传 false。提出修改意见时附同一个编号，只传文本，不传 confirm。

```json
{"session_id":"trip_01","query":"确认","confirm":true,"operation_id":"0123456789abcdef0123456789abcdef"}
```

- 操作编号由服务端生成，随待确认参数保存。用户确认后按中断 ID 恢复图，校验原始参数，编号通过 MCP 元数据传给数据库服务。操作编号与每次 HTTP 请求的 trace_id 用途不同。
- 同一账户和会话使用本地锁以及 MySQL GET_LOCK。持锁连接专用，结束时断开。SSE 断线后运行中的图继续持锁。忙碌响应有 meta.busy，客户端应保留待确认卡片。
- 同一个操作编号只能绑定同一账户、工具与参数摘要。账户行、订单行和库存行在业务事务内受保护。写入失败回滚，业务校验拒绝保留回执，系统异常回滚整个事务。丢失响应时在原卡片查询回执。committed 表示数据库已提交，rejected 表示未写入，404 也可能只是尚未提交。
- 幂等范围是一张确认卡片。重新发起并确认另一张卡片是新的业务请求。外部支付、航司出票及真实人工转接尚未集成。

## 永久删除单条会话

在「最近会话」中点标题右侧的垃圾桶，核对会话标题后点「永久删除」。关闭浏览器或退出登录只会清除标签页内的记录。要删除服务器上的会话，请在退出前完成此操作。若有办理结果尚不确定的操作，请先查询回执。

接口只采用登录身份，并与发送消息共用同一把会话锁。处理中的会话返回 409，可在回复结束后重试。服务端先删除 Redis 消息与轮次计数，再删除该会话所有 SQLite 检查点与待写入记录，涵盖子图及待确认操作。两种存储之间没有分布式事务。任一步出现存储错误会返回 503，部分清理可能已经完成。重试原请求即可，前端只在收到 204 后清除本地副本，并通知同一登录下打开的其他标签页。

已提交的订单、支付记录、幂等回执、账号级长期偏好和公共政策缓存独立保留。删除作用于在线数据库，已有备份遵循各自的保留周期。

## 运维边界

本地 SQLite 保存会话，适合单机运行。多主机需要共享 checkpoint。MySQL 命名锁要求所有工作进程连接同一主库，连接丢失会释放锁，业务去重另由事务唯一键保证。按活跃会话数预留数据库连接，并给认证与 MCP 连接池留出余量。数据库初始化账号和运行账号应分离。回执、会话文件及备份含旅客信息，须限制访问并按需要制定保留周期，避免在可重放期间删除回执。
