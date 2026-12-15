# TemisGuard v2.7 前端与成员 A 完成清单

验收日期：2026-12-03。范围：前端与成员 A 联合交付，不代表全项目完成。

| 责任方 | 已完成并验证 | 证据（仓库根目录相对路径） |
|---|---|---|
| 前端 / A | 30 个 v2.7 公开操作的方法与路径对齐；匿名会话、鉴权与 CSRF 结果符合预期。此项不代表所有认证后成功响应均已逐项验证。 | `outputs/current-route-matrix-20261202/summary.json` |
| 前端 | 类型、Lint、契约、生产构建与体积预算通过；170 项单测、125 项浏览器用例、七页四档生产性能通过。 | `outputs/ui-review-final-20261202-184306/verify.log` |
| 前端 / A | 真实中央服务的 Vue 联调覆盖审批、断线同请求续读、关账、回放、签名导出、角色隔离及债务；登记、运行、读数、债务与复核保留四档截图。 | `outputs/ui-a-closed-20261202-131650/browser`、`outputs/ui-a-closed-20261202-184807/browser`、`outputs/ui-a-closed-20261202-184841/browser` |
| A | 锁定环境三轮冻结回归通过：每轮 869 通过、1 登记跳过；用例身份和源码指纹一致。 | `outputs/a-review-freeze-20261202-184237/summary.json` |
| 前端 / A | Worker 失联能归为 UNKNOWN；旧段不重投。授权复核只追加事实；确认无副作用后可人工恢复同一运行到新段，确认已有副作用仍禁止恢复。 | `outputs/ui-a-closed-20261202-184408/browser/browser-smoke.json`、`outputs/outcome-review-rbac-20261202/summary.json` |
| A | 验证关账导出的可信签名与截断负例；离线用同一下载物中的冻结事实复算八项读数，与中央结果一致。未声称从原始全局事件重建事实。 | `outputs/ui-a-closed-20261202-130601/browser/signed-offline-readings.json`、`outputs/ui-a-approval-20261202-113122/browser/signed-offline-check.json` |
| 联合 | openJiuwen、LangGraph、OpenAI Agents SDK 经公共 HTTP/SSE 和真实在线模型完成批准、拒绝、超时，9/9 通过；Vue 与相同框架的独立 worker 已用本地模型回复分别跑通。两组是不同运行。 | `outputs/b-live-authorized-20261203-002756.json`，浏览器证据见联合交付流程 |
| 前端 | 320px 复核表单六个控件按序键盘聚焦，辅助功能名称和角色正确。 | `outputs/ui-a-closed-20261202-184841/browser/outcome-review-keyboard.json` |

未关闭事项见[本轮缺口清单](TemisGuard-v2.7_前端与成员A缺口清单_2026-12-03.md)。详细复现与证据索引见[联合交付流程](TemisGuard-v2.7_前端与成员A联合交付流程_2026-12-02.md)。

## 2026-12-04 追加完成项

- Agent 对话成为默认首页，支持创建与切换会话、发送与保存消息、分页和刷新恢复、原位审批、停止当前轮、逐轮账本入口。未知结果经确认无副作用后可继续发新消息，旧轮不重跑。
- 三框架真实 Vue/中央服务测试以固定本地回复覆盖写文件、删文件、Git 版本查询、本机裸库发布，以及审批拒绝、自然超时与取消无副作用。
- 三框架使用已获准的固定合成任务，通过真实 Vue、中央服务、SDK Worker 和在线模型的单次批准、拒绝、超时共 9 项。未发送会话历史，未将单次在线测试记为在线多轮。
- 最新门禁：1063 个固定后端 nodeid 三轮一致，每轮 1060 通过、3 登记跳过；前端 172 单测、126 浏览器用例、生产构建、预算与既有七页四档性能通过。真实对话页审批另有四档布局和 320px 键盘通过证据，不代替实际语音读屏。

持续待验收：在线模型使用会话前文、网络远端 Git 发布、实际语音读屏。逐项证据见[联合交付流程](TemisGuard-v2.7_前端与成员A联合交付流程_2026-12-02.md)。

## 2026-12-07 主线同步与跨轮上下文

- 本地合并 `origin/main@d3791e9`，解决三处冲突；未领取轮次按创建时间留认领窗口，窗口耗尽记为已知失败且不进复核队列。
- 会话历史接入模型：已完成轮次的用户原文与助手正文（附本轮工具名）写入上下文快照，随领取下发；失败或未知轮次不进入上下文；窗口 20 条消息、8000 字符。
- 历史与当前任务共用发送前隐私检查，命中邮箱、手机号或访问凭据时整轮暂停并且不构造模型客户端。
- 回归：`tests/platform tests/contracts` 360 passed / 1 skipped；全量 Python 1266 passed（其余 2 failed + 14 errors 为当前环境缺 `openjiuwen`，SDK 环境单独 128 passed）；前端 `npm run verify` 退出 0，172 单测、128 浏览器用例、八页 × 四档性能通过。
- 冻结回归：1092 个固定 nodeid 连跑三轮，每轮 1089 通过、3 登记跳过、0 失败，源码与依赖指纹一致（`outputs/a-review-20261207-r2`）。首轮第三轮出现临时目录 `PermissionError`，单测复跑通过，失败报告保留在 `outputs/a-review-20261207`。
- 恢复与延迟：worker 退出后 59.922 秒形成 UNKNOWN_OUTCOME；Gate P95 0.4285ms、意图落账 P95 14.333ms、结果落账 P95 11.243ms。

未关闭：跨轮在线模型验收、网络远端 Git、Narrator 实际读屏、C2 的 A 侧 typed debt 无损映射。C2 的 D 侧孤儿断言分母已补：`compute_run` 输出 `decision_scope_count`，评估 API 不再静默丢弃含孤儿断言的运行，管理快照与前端契约按范围计数核对分母。本轮未推送。

## 2026-12-07 C2 孤儿断言分母（D 侧）

- 引擎输出 `decision_scope_count = 真实决策 + 无归属断言`；孤儿不伪造决策 ID。评估 API 保留含孤儿断言的运行；管理快照投影与前端 `sample_runs` 契约改用范围计数核对证据类分母，样本列表标注“含无归属断言”。
- 验证：`tests/platform tests/contracts` 360 passed / 1 skipped；`tests` 全量 1089 passed / 3 skipped；冻结三轮 1092 nodeid 每轮 1089 通过、3 跳过、0 失败（当前源码指纹 `outputs/a-review-20261208-r7/summary.json`，C2 改动后的首轮通过记录 `outputs/a-review-20261207-r3b/summary.json`；未设 `PYTHONPATH=src` 的首轮环境失败报告见 `outputs/a-review-20261207-r3`）；前端 173 单测、128 浏览器用例、八页四档性能、构建与预算通过。
- 未推送。C2 的 A 侧 typed debt 无损映射仍待 A 提供映射事实。

## 2026-12-07 D3 生命周期与备份恢复（本地部分）

- 新增 `scripts/verify_platform_lifecycle.py`：独立配置与端口，三轮启动/健康检查/优雅停止 + 备份恢复校验；不启动 worker、不联网。
- 证据：`outputs/d3-lifecycle-20261207-r3/summary.json`，3/3 轮 healthy，启动 1.156–1.218 s，停止 0.14–0.204 s，端口释放；恢复库 `integrity_check=ok`、schema 5、29 表行数一致、SHA-256 相同。
- 未关闭：CI 失败注入需托管 CI 运行环境。未推送。

## 2026-12-07 D3 容器镜像与干净环境

- 由 Git 跟踪文件树构建 `temisguard/app:v2.7` 与 `temisguard/web:v2.7`；新增 `scripts/verify_docker_lifecycle.py`，独立 compose 项目三轮 `up --wait → 健康 → HTTP 探针 → down`，停止后从命名卷读取 schema。
- 证据：`outputs/d3-docker-20261207-r3/summary.json`，3/3 轮 PASS，up 12.91–12.99 s、down 1.89–1.98 s，app/web healthy，`/healthz` 200，停止后无残留容器，卷 schema 5；宿主 8080 被其他项目占用，演练用 18080 覆盖并同步 `TEMIS_PUBLIC_ORIGIN`。
- 干净环境：`outputs/d3-docker-20261207-r3/clean-env-worker.json`，`python:3.12-slim` 安装 `.[api,ledger_crypto]` 后 worker 入口正常。
- CI 失败注入（本地）：按工作流同一命令注入失败测试，退出 1（`1 failed, 232 passed, 1 skipped`）；清理后复跑退出 0（`232 passed, 1 skipped`）。证据 `outputs/d3-docker-20261207-r3/ci-failure-injection.json`。托管 GitHub Actions 红色构建仍未触发。
- 未关闭：托管 CI 红色构建；镜像按设计不含三框架 SDK worker。未推送。

## 2026-12-07 D3 无密钥交付包

- 新增 `scripts/build_delivery_package.py`：仅打包 Git 跟踪文件，跳过密钥文件名，逐文件扫描 PEM/OpenAI/GitHub/AWS/Bearer 特征，输出确定性 ZIP、清单与扫描报告；占位符单独记录。
- 证据：`outputs/delivery-20261207-r2/`，源提交 `e2e189a`，2092 文件、103,151,573 字节、ZIP 可读、`secret_hits=[]`，2 条已声明占位符；无跳过文件。
- 未推送。

## 跨轮文件指代及标题编辑

- 前端/中央服务/worker：同会话历史文件引用在本机解析，真实路径在审批意图中绑定，不额外写入模型历史。三框架共享受控 `edit_markdown_title`，只改 Markdown 开头一级标题。
- 本地平台、适配器与执行器测试覆盖跨会话隔离、审批前无许可、批准/拒绝及正文保留。Python 3.12 全量 `tests` 单轮复验 1100 通过、3 跳过，退出码 0。三框架在线浏览器验收仍开放。
