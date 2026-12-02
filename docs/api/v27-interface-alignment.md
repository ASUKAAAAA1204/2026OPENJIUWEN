# TemisGuard v2.7 前后端接口对齐与缺口清单

> **合并后现状（2026-12-02，bridge 基线 `0eaad70`）**：合并本机 `origin/main@0ef406f` 后，中央服务已随分支引入。下列 28 个方法与路径均匹配 [生成的 OpenAPI](generated/openapi-v27.json)。字段、权限和真实 Vue 业务链路仍待联验。启动中央服务使用 `scripts/run_platform.py`，不要用旧只读 `scripts/serve_api.py` 代替。以下“未注册”的结论仅保留为合并前历史。

基线：2026-12-01；本地 HEAD ada908e。范围为当前工作树的正式工作台适配器与可加载的 FastAPI 应用，不包含其他分支、未接 HTTP 的 Python 模块或部署环境。

## 已有接口及对齐处理

| 后端路由 | 响应/输入 | 与正式工作台的关系 |
|---|---|---|
| `GET /api/ars` | 可选 `run_id`；v1 ARS 信封 | 旧读数，不能代替 v2.7 evaluations |
| `GET /api/plan` | 可选 `run_id`；v1 计划信封 | 不是 v2.7 管理报价 |
| `GET /api/gate` | 可选 `run_id`；读旧账本并校验，返回 v1 Gate 信封 | 不是 v2.7 执行判定、人工审批或发布评估接口 |
| `GET /report.json` | 可选 `run_id`；报告原文，无信封 | Legacy 的 `GET /api/report?scenario=…` 路径、参数和 Report 结构都不同，留空不硬接 |

证据：[FastAPI 路由](../../scripts/serve_api.py#L93)、[v1 契约](API_CONTRACT-v1.md)、[Legacy 客户端](../../ui/src/api/client.ts#L19)。另注册 OpenAPI 元数据端点，不计业务接口。

开发代理默认对齐后端 CLI 端口 **8008**；若实际运行在其他端口，在启动 Vite 前设置 `TEMISGUARD_API_TARGET`（例如 PowerShell：`$env:TEMISGUARD_API_TARGET = "http://127.0.0.1:8000"`）。不重写 v2.7 路径，不更改生产部署配置。

## 正式工作台缺口

运行时 OpenAPI 注册了 4 个旧版业务操作、0 个 v2.7 操作。正式工作台在 15 个业务组中期望 28 个 HTTP 操作，当前均未注册；保留现有 UI 和适配器，待后端实现后逐项联调，不以 mock、v1 数据或本地推断填补。

| 优先级 | 能力/契约 | 未注册操作 | 联调关闭条件 |
|---|---|---|---|
| P0 | [会话](v27-session-frontend-contract.md) | `GET /api/v27/session`<br>`POST /api/v27/session/login`<br>`POST /api/v27/session/logout` | 匿名及登录快照、Cookie、CSRF、角色与数据范围；退出后服务端撤销。 |
| P0 | [运行登记与生命周期](v27-lifecycle-frontend-contract.md) | `GET /api/v27/run-context`<br>`POST /api/v27/runs/create`<br>`GET /api/v27/runs/{run_id}/lifecycle`<br>`POST /api/v27/runs/{run_id}/resume`<br>`POST /api/v27/runs/{run_id}/close` | 可用框架、目录与 Skill 必须来自授权清单；创建幂等、恢复段号与修订冲突。 |
| P0 | [执行流](v27-execution-stream-frontend-contract.md) | `GET /api/v27/runs/{run_id}/execution-state`<br>`POST /api/v27/runs/{run_id}/execute` | 按段查询状态；SSE、Last-Event-ID 续读及同一请求不重复执行；未知结果不报成功。 |
| P0 | [人工审批](v27-approval-frontend-contract.md) | `GET /api/v27/approvals`<br>`POST /api/v27/approvals/{approval_id}/respond` | 审批绑定原决策、参数、范围和版本；过期、重复提交及审批后恢复。 |
| P0 | [运行列表](v27-runs-frontend-contract.md) | `GET /api/v27/runs` | 授权过滤、搜索、稳定游标与分页。 |
| P0 | [审计详情](v27-audit-frontend-contract.md) | `GET /api/v27/runs/{run_id}/audit` | 验证运行归属、意图和结果关联、快照一致性。 |
| P1 | [决策事件](v27-events-frontend-contract.md) | `GET /api/v27/runs/{run_id}/decisions/{decision_id}/events` | 同一运行、决策绑定；有序返回脱敏事件，区分未知和空。 |
| P1 | [断言](v27-claims-frontend-contract.md) | `GET /api/v27/runs/{run_id}/claims` | 返回运行内断言和证据引用，明确不可读状态。 |
| P1 | [债务](v27-debt-frontend-contract.md) | `GET /api/v27/debts`<br>`POST /api/v27/debts/{debt_id}/resolve` | 权限过滤、归属去重、证据及修订校验；消解只追加。 |
| P1 | [证据导出](v27-export-frontend-contract.md) | `POST /api/v27/runs/{run_id}/export` | 授权与导出留痕，返回脱敏 JSONL，不使用旧报告代替。 |
| P1 | [规则回放](v27-replay-frontend-contract.md) | `POST /api/v27/runs/{run_id}/replay` | 绑定证据和策略快照，只重判不执行工具。 |
| P1 | [设置](v27-settings-frontend-contract.md) | `GET /api/v27/settings` | 返回生效配置、工具和框架状态，不用静态值冒充可用性。 |
| P1 | [策略](v27-policy-activation-frontend-contract.md) | `GET /api/v27/policies`<br>`POST /api/v27/policies/activate` | 版本目录与哈希、预期 revision、权限、切换及回滚回执。 |
| P2 | [版本读数](v27-evaluation-frontend-contract.md) | `GET /api/v27/evaluations` | v2.7 八项读数、样本覆盖、比较范围与修订；不映射旧 ARS 评分。 |
| P2 | [管理](v27-management-frontend-contract.md) | `GET /api/v27/management`<br>`POST /api/v27/management/configure`<br>`POST /api/v27/management/assess-release`<br>`POST /api/v27/management/quote` | 绑定真实评估快照、管理修订和授权；通过发布评估不等于已发布。 |

## 联调验收顺序

1. P0：用真实账号完成登录 → 创建 → SSE 执行 → 审批 → 同请求恢复 → 审计追溯；校验未授权不返回数据、失败意图落账不执行、重试不重复执行。
2. P1/P2：按表逐项用实际 HTTP 回执和账本记录验证。确认路径与方法、查询与请求体、响应字段、401/403/404/409、缓存策略；业务写操作另验 CSRF、幂等和修订绑定。
3. 路由注册只代表入口存在。通过接口契约和真实页面联调后，才将条目标记为“已对齐”。前序契约中关于“默认预览/选择器”的描述早于当前正式入口；接入方式以当前代码为准。

## 复查命令

```powershell
python -c "from scripts.serve_api import app; print([(r.path, sorted(r.methods)) for r in app.routes]); print([p for p in app.openapi()['paths'] if p.startswith('/api/v27')])"
python -m pytest tests/test_c_api.py tests/test_c_api_schema.py -q
```

## 本轮验证记录

- 应用可导入并读取路由表与 OpenAPI：4 个旧版业务操作，0 个 v2.7 操作。
- Vite 配置实测默认解析到 `http://127.0.0.1:8008`，环境变量覆盖后解析到 `http://127.0.0.1:8000`。
- API 回归：8 项通过，10 项失败；失败用例在本地 Python 加载 `_ssl` DLL 时中止，未完成 HTTP 回归。修复本地运行环境后重跑。

## 中央服务本地联调

Vite 默认代理至中央服务 8000；旧只读服务 8008 不再是默认目标。使用开发专用配置副本，将 `server.public_origin` 设为浏览器实际访问的 Vite 地址（默认 `http://127.0.0.1:5173`），保留 Origin/CSRF 检查，不修改生产配置。后端自定义端口时使用 `TEMISGUARD_API_TARGET` 覆盖。
