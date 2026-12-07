# TemisGuard v2.7 接口变更记录

## 2026-12-03 未领取 turn 恢复与 worker 原生委派

- 修复恢复扫描误杀未领取 turn：`starting` 且 `worker_id IS NULL` 的 turn 按
  `created_at` 加 55 秒判断领取超时，不再因缺少心跳立即置 `unknown`。
  新增回归用例 `test_unclaimed_turn_has_claim_grace`。
- 新增内部端点 `POST /internal/v1/runs/child`：已认证 worker 依据已放行的
  `delegate` 决策创建子运行；父决策、父轮次与 worker 绑定，同一父决策默认只建一个
  子运行，`(parent_run_id, parent_decision_id, request_id)` 幂等。
- 数据库迁移 v4：新增 `delegations` 表与 `parent_decision_id` 索引。
- 生产适配器注册 `delegate_task`：openJiuwen、LangGraph、OpenAI Agents SDK
  共用同一委派处理器，子运行身份由 worker 上下文绑定。
- 委派放行判定采信 `ALLOW`、`REWRITE` 复判 `ALLOW` 与 `ASK` 批准；
  `DENY`、`NONE` 拒绝
- 子运行默认继承父运行身份，允许 worker 覆盖工作区、框架与 Skill；
  跨框架委派写入审计标记
- `run.delegate.create` 审计记录包含父运行、父决策与子运行。

## 2026-11-27 大快照落盘（backend 分支）

- `snapshots` 增加 `storage`（`inline` / `file`）；超过
  `storage.snapshot_inline_max_bytes` 的快照写到
  `storage.snapshots/<aa>/<sha256>.json`，`body` 存相对路径。
- 读取时校验内容摘要；文件缺失或摘要不符抛错，不回退空值。
- 导出、决策意图/结果、回放、决策日志校验都通过同一存储根读取。
- 兼容：既有 inline 快照行为不变；迁移 v3 为旧表补 `storage` 列。
- 新增平台测试 `test_snapshot_storage.py`。

## 2026-11-27 可观测性：JSON 日志、指标与 OTel（backend 分支）

- 新增单行 JSON 日志：`ts`、`level`、`component`、`event`、`request_id`、
  `run_id`、`turn_id`、`decision_id`、`status`、`latency_ms`、`session_prefix`；
  密码、CSRF、token、密钥、原始参数与完整输出一律脱敏或丢弃。
- 新增 `GET /metrics`（Prometheus 文本）：默认关闭（404），仅回环或
  `Authorization: Bearer $TEMIS_METRICS_TOKEN` 可读（否则 401）；标签只取有限枚举。
- 九项指标：意图/结果落账、Gate 耗时、SSE 连接数、worker 重启、未知结果、
  审批等待、写队列深度、链校验失败。
- 可选 OTel（`TEMIS_OTEL_ENABLED=1` + `[otel]` 依赖）；关闭或缺依赖时跳过，
  不改变导出与审计输出。
- `scripts/run_platform.py` 关闭 uvicorn access log，避免与 JSON 日志重复。
- 新增平台测试 `test_observability.py`。

## 2026-11-27 取消、停机与恢复时延（backend 分支）

- 新增 `POST /api/v27/runs/{run_id}/cancel`：按 `(run_id, request_id)` 幂等，
  无活动 turn 返回 409 `TURN_NOT_CANCELLABLE`，越权返回 403 `CANCEL_NOT_ALLOWED`；
  未领取的 turn 直接置 `cancelled`，执行中的 turn 进入 `cancelling` 等 worker ack。
- 新增内部端点 `GET /internal/v1/turns/{turn_id}/control`：worker 轮询取消标志与截止时间。
- SSE 新增事件 `turn_cancel_requested`；`turn_failed.outcome` 扩展 `cancelled`
  （向后兼容枚举扩展）。取消时待审批置 `cancelled`，审批不可再消费。
- 停机顺序：拒绝新写入（503 `SHUTTING_DOWN`）→ 发起取消 → 等 `shutdown_grace_seconds`
  → 未终态 turn 记 `unknown` 并进复核队列 → 停 worker → 刷新写队列。
- 心跳丢失阈值 60→55 秒、恢复扫描 10→5 秒，最坏标记落在 55–60 秒。
- 数据库迁移 v3 的 `turns.status` 已容纳 `cancelling` / `cancelled`。
- 新增平台测试 `test_control_contract.py`、`test_shutdown_contract.py`。

## 2026-11-27 安全边界与内部限流（backend 分支）

- `/internal/v1/*` 增加 1 MiB body 上限（413 `INTERNAL_BODY_TOO_LARGE`）、
  令牌桶限流（429 `INTERNAL_RATE_LIMITED` 并带 `Retry-After`）与请求超时
  （504 `INTERNAL_TIMEOUT`）；公共路由不受影响。
- Gate 的 `vcs_publish` 校验 `security.git_allowed_remotes` 与
  `git_allowed_branches`，只支持 `fnmatch` 的 `*`；空清单 fail closed，返回
  `GIT_REMOTE_NOT_ALLOWED` / `GIT_BRANCH_NOT_ALLOWED`。`ToolExecutor.git_publish`
  在 dry-run 前二次校验，防止绕过 Gate。
- 受控命令按配置设置 CPU、内存、写文件与句柄上限；POSIX 用 rlimit，Windows 用
  Job Object，未生效时结果标记 `command_limits=partial`。超限统一为执行失败。
- worker claim 下发 Git 允许清单与命令资源上限，worker 不得自行放宽。
- 新增平台测试 `test_internal_limits.py`、`test_command_limits.py`。

## 2026-11-27 导出签名检查点（backend 分支）

- 新增 `GET /api/v27/runs/{run_id}/exports/{export_id}/checkpoint`：返回单次导出的
  Ed25519 签名清单，权限与导出相同，绝不返回私钥；缺少检查点返回 404
  `CHECKPOINT_MISSING`，指纹不符返回 409 `CHECKPOINT_INVALID`。
- `POST /api/v27/runs/{run_id}/export` 在配置私钥时生成侧车
  `export-<sha16>.jsonl.checkpoint.json`，并新增响应头
  `X-Export-Checkpoint-SHA256`、`X-Export-Checkpoint-Id`、
  `X-Export-Checkpoint-Status`；无密钥时状态为 `unavailable`，不伪造签名。
- 新增 `scripts/init_checkpoint_key.py`（生成密钥对，拒绝覆盖）、
  `scripts/verify_export.py`（0 PASS / 3 FAIL / 4 缺检查点）。
- `scripts/backup_db.py` 默认用配置私钥签名，新增 `--no-checkpoint`；
  `scripts/verify_ledger.py --database` 新增 `--checkpoint` 与 `--public-key`。
- 数据库迁移 v3：`exports.checkpoint_sha256`、`snapshots.storage`，并扩展
  `turns.status` 以容纳取消状态。
- 新增部署文档 `docs/deploy/BACKUP.md`（cron、systemd、Windows 任务计划）。
- 兼容：未配置私钥时导出行为不变，响应头仅新增。

## 2026-11-26 后端完善批次 1（backend 分支）

- 新增 `POST /api/v27/runs/create` 可选字段 `parent_run_id`：委派子运行记录父运行，
  父运行关闭后拒绝新建子运行，委派链最多 3 条边；运行列表与审计随之返回父子关系。
- `/readyz` 增加 `mode`（normal/readonly）与 `startup`。拉起 worker 后最多等待
  `server.startup_wait_seconds`（默认 30，`0` 关闭）；超时降级为只读就绪，不再把
  “无 worker”报成可执行。
- 独立校验入口 `scripts/verify_ledger.py --database <platform.db>`：只读打开 SQLite，
  输出 PASS/FAIL/UNVERIFIED、事件数、链头与首个断点；退出码 0/3/4。
- 新增 `scripts/verify_decision_coverage.py`：从账本计数 11 类决策，区分
  covered/unhooked/missing；`--require-covered` 用于硬门禁。
- 新增 `requirements/m2-frameworks-py312.lock.txt`（LangGraph 1.2.22、
  OpenAI Agents SDK 0.25.0 及其 61 项联合清单）。
- 新增平台测试：SQLite 链篡改/截断、启动门控、父子委派、11 类覆盖、断言追溯、
  60 秒崩溃恢复、3 轮 + 2 次 resume、协议层场景矩阵、示例脚本实跑。
- 兼容：`POST /api/v27/runs/create` 未传 `parent_run_id` 时行为不变。
- `types.ts` 明确为不交付产物：`openapi-v27.json` 是唯一机器可读来源，前端如需
  可在本地用 `openapi-typescript` 生成；不写入 `ui/`。

## 2026-11-26 后端首次交付（backend 分支）

- 新增公共接口：会话、运行、执行 SSE、事件、断言、审批、债务、评估、回放、策略、管理、导出、设置、审计兼容接口。
- 认证：本地账号 + Argon2id + 服务端会话 + CSRF；角色输出为 PRD 中文五角色。
- 契约：请求模型由 Pydantic 生成 OpenAPI；SSE 事件为独立 JSON Schema。
- 兼容：保留 `/api/ars`、`/api/plan`、`/api/gate`、`/report.json`，但要求登录会话。
- 内部协议：`/internal/v1/*` 不包含在公共 OpenAPI 与本文档中。
- 未变更：`ui/` 本次未修改；旧 ARS 账本 `ledger.json` 与 v2.7 SQLite 主账本分离。

## 已知未完成（不得据此宣称验收）

- openJiuwen `0.1.20.post1` 已在 3.12 锁定环境安装并完成在线复验；CI 干净环境按
  `requirements/m0-jiuwen-py312.lock.txt` 安装。`+temis.1` 补丁构建是否用于正式演示
  仍待评测决定。
- 三个正式适配器（openJiuwen `ReActAgent` / LangGraph `ToolNode` / Agents SDK
  `Runner`）已注册 `write_file`、`delete_file`、`run_command`、`http_request`、
  `git_publish` 与 `delegate_task`；写入、删除、命令、通知、Git、改写、取消与并发的
  在线记录见 [B_DEMO_WORKERS.md](../../handoff/B_DEMO_WORKERS.md)。委派仍需团队按
  M2 矩阵补一轮三框架在线复验记录。
- 服务端取消端点 `POST /api/v27/runs/{run_id}/cancel` 已在迁移 v3 后提供。
- `types.ts` 不随后端交付，也不作为 v2.7 契约源；前端手工维护旧 Studio 类型并为 v2.7
  关键字段加契约测试，后端机器可读来源仍是 `openapi-v27.json`
- 发布闸、报价与版本比较的规则/费率是后端显式版本化配置；生产阈值与±20% 报价准确率仍需真实数据验收。
- 投影重建 CLI 尚未实现；`turns.request_id`/`request_hash` 的事件来源口径待定。
- M5 硬门禁（shadow ≥100 次、红队 10 样本、回放 ≥90%、导出独立复核）尚无 v2.7 报告。
