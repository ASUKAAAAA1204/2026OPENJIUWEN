# 前端与成员 A 联合交付流程

基线：`codex/workbench-refinement@0eaad70`，已包含本机 `origin/main@0ef406f`。测试使用独立 SQLite、工作目录、账号和数据；不覆盖已有截图及输出。

| 顺序 | 前端 | 成员 A | 退出条件 |
|---|---|---|---|
| 1. 环境与基线 | 启动中央服务与 Vite；核对 28 个操作的实际响应，优先会话、运行、审批、SSE | 固定 Python 3.12 锁、源码和 nodeid；查找历史三轮证据，缺失则同一基线补跑 | 后端健康、同源登录可用；冻结报告可追溯，跳过有登记 |
| 2. 执行与恢复闭环 | 用真实 API 验证登记、审批、同请求续读、审计及导出；区分未知结果与失败 | 先落意图后执行；在隔离工作区验证进程中断、60 秒内 UNKNOWN_OUTCOME、原 run_id/递增段号和无重复副作用 | 浏览器与账本证据能按同一运行关联；批准、拒绝、超时、断流与权限负例均有回执 |
| 3. 导出与复算 | 校验下载内容、回放回执、债务、读数、策略与管理界面 | 用可信外部公钥验证签名检查点、检测尾截断；移除 OTel 后独立复算，与 C 核对分母和债务历史 | 导出可离线验证；缺证据不冒充成功；页面与同一快照一致 |
| 4. 终验与交接 | 全量前端门禁、真实数据四档截图、键盘/读屏、性能 | 归档冻结回归、恢复时间线、重启记录、验证器输出和复算报告 | 逐项留存命令、结果、版本及限制；夹具、真实服务与在线 worker 证据分别统计 |

执行顺序：先验证现有平台契约，暴露回归；再做浏览器跨层测试及成员 A 的进程级故障验证。只有实际运行结果能关闭对应条目；不以已有静态 OpenAPI、单测或模拟 worker 代替真实业务验收。

## 恢复阶段待关闭的两个独立场景

1. **已认领后断心跳**：以最后心跳为起点，45 秒认定丢失、每 10 秒扫描，观测 UNKNOWN_OUTCOME 的实际落账时间。须证明进程退出后的恢复不是测试直接写入终态。
2. **未认领仍在队列**：当前执行创建时 worker_id 和 claimed_at 均为 NULL；恢复查询把 LEFT JOIN 得到的空心跳立即视为丢失，扫描撞上刚提交任务时可能误判。该场景需要按创建时间留认领窗口，且窗口耗尽要区分“未调度”与“可能已有副作用”。补齐定时扫描边界、浏览器终态与事件回执测试后才能关闭。

冻结基线运行期间不修改其指纹覆盖的源码、测试和基线文档；本节位于 docs/plan，不计入该指纹。

未认领场景已在隔离平台复现：真实服务登记后，使用正式 start_turn 创建轮次，1 秒后调用同一恢复扫描，返回 fresh_unclaimed_turn_recovered_at_1s: True。修复及回归待当前冻结批结束后应用，避免再次污染证据。

## 独立复算联调证据

- 有审批和工具结果的真实浏览器下载已完成签名和截断负例；对应运行为 RUN-AF89486CE7AD2E5915692049。
- 对同一运行的中央 SQLite 实际调用 M1 独立评测器退出 2；证据：outputs/ui-a-approval-20261202-113122/m1-probe.log。首条 RUN_CREATED 因 framework、owner_user_id、policy_version、skill_id、skill_version、whitelist_version、workspace_id 被拒绝。实际导出的 JSONL 则不在 M1 既有 CLI 的输入类型中。
- 仅在内存诊断暂时投影登记字段后，下一条 GATE_DECIDED 又因 args_snapshot_ref、attempt_id、risk、summary、turn_id 被拒绝，证明不是单一字段问题；诊断没有改写或重签源数据。
- 正式接入需独立验证中央导出签名与快照，然后按明确的中央版本契约映射登记、决策和回执字段；未知字段与缺证据仍保持严格。侧车为探针标注（工具结果时间不是运行关闭时间），不能作为真实八项读数验收。

关闭运行的中央 JSONL 现包含版本化 evaluation_input（冻结 RunFacts，不包含已算读数）；打开状态或缺旧快照时明确报告 finalized_inputs_not_exported。离线验证先核对独立签名回执、指纹及运行/Skill/策略/白名单/关账时间绑定，再复用指标引擎计算八项。平台契约测试将同一签名下载物的计算结果与中央持久化读数逐项比较，三项导出/回放测试通过。该校验不证明冻结事实可以仅由全局事件逆推出；仍需真实 Vue 关账下载与跨账号、真实 SDK 场景验收。

## 联合交付核对表

| 验收项 | 结果与证据 |
|---|---|
| A 锁定基线 | outputs/a-joint-release-20261202-130700/summary.json：Python 3.12，锁校验通过；三轮每轮 866 通过、1 登记跳过、无失败/错误；867 nodeids 与源码指纹一致。 |
| A 恢复时限 | tests/platform/wallclock_recovery_probe.py：已批准的本地测试子进程写入后故障退出，49.922 秒观测到同一 attempt 的 UNKNOWN_OUTCOME。拒绝未核对的恢复和新请求；已知失败恢复另有平台测试。未将该探针记为真实 SDK 运行或人工复核解除闭环。 |
| 浏览器主链路 | outputs/ui-a-closed-20261202-130601/browser：真实中央服务+Vue，本地协议 worker；登录→登记→审批→关账→下载。|
| 否决、超时 | outputs/ui-a-closed-20261202-130855/browser 与 outputs/ui-a-closed-20261202-130951/browser：拒绝/超时均无文件副作用。|
| SSE | outputs/ui-a-closed-20261202-131120/browser：真实 HTTP 订阅断开后用原请求从游标 1 续接 2–5，同一轮次；不是 Vue 自动重连实测。|
| 权限 | outputs/ui-a-closed-20261202-131243/browser：独立开发者浏览器看不到管理员的运行，审计与导出均 403。|
| 离线读数 | outputs/ui-a-closed-20261202-130601/browser/signed-offline-readings.json：与关闭运行同一下载物，签名通过，离线八项与中央冻结读数一致。不是用原始全局事件完整重建事实，也未复算跨运行聚合。|
| 前端门禁 | outputs/ui-a-final-20261202-130729/verify.log：已通过静态、170 单测、构建和预算；E2E/性能以进程最终结果为准。最新联调脚本另经 node --check 与 ESLint 通过。|

待闭合：真实 SDK 在线联调（外部数据发送需明确批准）、Vue 自身连接被断开后的自动重连、实际语音读屏、真实数据下债务/回放/策略/管理的完整联验、未知结果复核后的安全解除，以及全量门禁终态。路径方法匹配与功能实测分开记账。

终验更新：隔离副本 npm run verify 正常退出 0：170 单测、125 浏览器用例、生产 7 页面 × 4 宽度性能通过。Vue 自身 SSE 提前 EOF 测试通过（outputs/ui-a-closed-20261202-131650）；原请求游标 3 自动续连。真实本机闭账任务在 Vue 上完成只读回放 MATCH、单次读数展示，并读取管理与债务资源，均 HTTP 200（outputs/ui-a-closed-20261202-131819）。管理写操作和债务消解不在该样本范围，线上 SDK 与实际读屏仍未关闭。

### 三框架本地执行验收补记

`tests/platform/sdk_offline_probe.py` 已执行 openJiuwen 0.1.20.post1、LangGraph 1.2.22、OpenAI Agents SDK 0.25.0 的原生调度，经实际 FileAdapter、WorkerHooks 与文件工具验证。每个框架四项共十二项：批准后仅一次落盘并回报 EXEC_FINISHED；拒绝、超时和无工具轮次均不落盘。审批响应与模型步骤来自本地夹具，未调用在线模型，也未把该探针视为浏览器和实际 SDK worker 同链路证据。结果：`outputs/sdk-offline-20261202/summary.json`。

### 补充联调回执与待关闭项

- `outputs/ui-a-closed-20261202-133208/browser/runtime-route-matrix.json`：真实应用的匿名权限检查覆盖 28 个操作，26 个 401；会话查询 200、登录缺 CSRF 403。不能据此推断 28 个操作都已验证认证后的成功数据契约。
- 浏览器的管理开关变更和回滚、发布评估 BLOCK、两条缺证据债务与报价，以及单条债务消解分别见 `outputs/ui-a-closed-20261202-{132035,132243,132346,132625}/browser/browser-smoke.json`。消解用结构化测试证据，不覆盖真实证据上传。
- `outputs/ui-a-closed-20261202-132734/browser/browser-smoke.json`：已知失败后保持原 run_id，段号 1→2；幂等回执一致，没有重复文件。
- `outputs/a-joint-handoff-20261202-133121/summary.json`：冻结基线三轮通过，每轮 867 项通过、1 项登记跳过；最新新增离线 SDK 和浏览器故障探针是独立验收，并不属于这份冻结回归。
- 未知结果复核：PRD F6 要求入人工队列且不自动重试。当前中央服务已有队列入账和恢复拦截，未找到授权复核后解除的服务入口。不能以直接更新数据库或把 UNKNOWN 改成已知失败代替人工复核。

- 失联浏览器验收通过：`$env:TEMIS_JOINT_WORKER_LOSS='1'; & scripts/verify_ui_central_local.ps1`（PowerShell 7）。批准后临时文件只写一次，worker 不回报不续心跳；从落盘后约 45.07 秒，原 SSE 请求以同一 turn 返回 turn_failed/unknown，导出含同决策唯一 UNKNOWN_OUTCOME。Vue 返回运行详情显示“结果待核对”，不提供启动按钮。证据：`outputs/ui-a-closed-20261202-182448/browser`；这是失联提示与重试保护，不是人工解除。

### 真实 SDK 独立进程联调

PowerShell 7：`& scripts/verify_ui_central_local.ps1 -SdkFramework <框架名> -CloseRun`。Vue 经真实中央 HTTP，独立真实 worker 执行 SDK 原生工具链；只替换在线模型回复，未向外部发送请求。所列三组均目测前由程序核对：批准前无文件，批准后文件内容一致，Vue 显示本轮完成并关账，同运行导出各含唯一 EXEC_FINISHED。记录：

- openJiuwen：`outputs/ui-a-closed-20261202-182818/browser/browser-smoke.json`，`RUN-4652D3FCB5A0011042E5C2B4`。
- LangGraph：`outputs/ui-a-closed-20261202-182832/browser/browser-smoke.json`，`RUN-BC2831684A183738B62C9ED5`。
- OpenAI Agents SDK：`outputs/ui-a-closed-20261202-182843/browser/browser-smoke.json`，`RUN-BEC799A15C15317CF7E03E10`。

这组证据不关闭在线模型联调、授权人工复核解封或实际读屏。

### 人工复核与恢复联调

- 两个新增契约：`GET/POST /api/v27/runs/{run_id}/outcome-review`。POST 仅平台管理员或值班人员；使用会话、CSRF、版本、原段/轮次/复核编号与幂等校验。复核者必须确认原工作进程已停并核对该轮全部外部副作用，填写证据引用与说明；无法查明则不提交。证据引用是人工可查定位，不是平台自动证明。
- 复核只追加 `TURN_OUTCOME_REVIEWED` 与审计，原始未知终态不改。只有 `confirmed_no_effect` 且无已成功的工具结果才可由有执行权限的账号另行恢复到新段；`effect_present` 不可恢复。复核本身不启动工具，旧段永久禁止重新投递。关闭运行依旧只读。
- Vue 与真实中央服务验收：隔离协议 worker 获得执行许可但未写文件，恢复扫描约 45.07 秒报告未知；Vue 完成授权复核，再手动恢复同一运行至第 2 段，文件仍不存在；导出含原 UNKNOWN_OUTCOME 与复核凭证。回执：`outputs/ui-a-closed-20261202-183630/browser/browser-smoke.json`。平台集成回归 48 项通过，含有副作用仍不解封、无 CSRF 拒绝、错误轮次拒绝、幂等重放、旧段拒绝。此前 28 操作权限矩阵不包含新加两个操作；生成 OpenAPI 已与新路由同步。

### 读写边界与最新门禁

- 首次冻结在前端命令边界检查失败：组件内直接发送人工复核写命令。已把请求移到 `outcomeReview.ts`，该模块单独绑定 `docs/api/v27-outcome-review-frontend-contract.md`。同源、no-store、会话 CSRF 与幂等检查仍保留，边界与人工复核针对性回归 9 项通过。
- 键盘实测：真实 Vue 与中央服务的 320px 复核页，六个控件依次可通过 Tab 聚焦，名称/角色正确，无横向溢出，复核后恢复到新段仍成功。证据 `outputs/ui-a-closed-20261202-184054/browser/outcome-review-keyboard.json`，另有同目录截图。该记录未验证真实语音输出，本机发现 Windows Narrator，未在用户桌面启动。
- 修复后锁定三轮目录：`outputs/a-review-freeze-20261202-184237`；修复后 `npm run verify` 快照：`outputs/ui-review-final-20261202-184306`。待进程最终退出和逐轮核对后才能正式关闭门禁，不用旧快照替代。

### 终验人工签收步骤

在隔离环境，用本机 Windows Narrator 或团队认可的语音读屏工具直接收听，不以浏览器辅助功能树代替。记录 Windows 版本、浏览器与读屏版本、键盘操作、实际播报、结果及异常截图。只进入合成测试运行，不打开真实任务或凭据。

| 场景 | 操作 | 签收条件 |
|---|---|---|
| 运行与审批 | 在真实数据的工作台打开运行，用 Tab 到审批提示与按钮；审批页依次移到确认框和动作 | 能区分等待审批、批准、拒绝和已过期；控件名称与当前运行绑定，未完成不会播报成执行成功 |
| 未知结果复核 | 打开已进入 UNKNOWN 的合成运行；键盘读取复核、遍历结论与证据、提交试验复核 | 实际播报待核对、确认项和成功/失败反馈；未复核不会给出再次启动入口，复核不自动执行 |
| 债务、读数、导出 | 进入证据与债务、版本评估、回放、导出区域 | 加载、空状态、权限失败和成功能区分，焦点可返回发起控件，不把缺证据读成成功 |

在线模型签收与以上操作分开。外部服务仅允许发送预先确认的合成任务、工具 schema 与运行必需的模型协议字段；禁止发送仓库内容、既有任务、审批账本或非测试身份数据。授权前只保留本地固定回复证据。实际在线验收须保存脱敏运行号、框架及模型版本、批准/拒绝/超时结果与账本/文件证据，不保存密钥。

- 拆分命令后的正式联调重跑成功：`outputs/ui-a-closed-20261202-184408/browser`。从约 45.01 秒发现未知，确认无副作用后恢复同一运行至第 2 段，旧段不重投，测试文件始终不存在；最终前端门禁快照中的命令文件与工作树 SHA-256 一致。

### 终验结果：提交 2c5fd32 的产品源码

| 验收门 | 权威证据 | 结果 |
|---|---|---|
| A 锁定三轮 | `outputs/a-review-freeze-20261202-184237/summary.json` | PASS；870 个固定 nodeid，每轮 869 通过、1 登记跳过；三轮测试身份及源码指纹一致 |
| 前端最终门禁 | `outputs/ui-review-final-20261202-184306/verify.log`；同目录 `docs/reviews/ui/quality-round-72/performance.json` | 类型、lint、样式、契约、生产构建和体积预算通过；170 单测、125 浏览器回归、七页 × 四档生产性能通过 |
| 四档真实数据截图 | `outputs/ui-a-closed-20261202-184807/browser`、`outputs/ui-a-closed-20261202-184841/browser` | 1440/1024/390/320 px：登记、执行、关账、读数、管理评估、开放与已消解债务、未知结果和复核；全部捕获前检查无横向溢出 |
| 复核权限分离 | `outputs/outcome-review-rbac-20261202/summary.json` | 匿名 401；他人开发者 403；审计和运营仅可读；值班可复核但不可恢复，由具备运行执行权限的账号另行恢复 |

最后仍待签收：对三框架的在线模型实测、实际语音读屏。当前不把本地模型回复或辅助功能树记为通过；没有在未授权状态下发送外部请求。

- 新版接口对齐补验：生成 OpenAPI 与实际应用的 30 个 v2.7 方法/路径集合完全一致；对全部操作用有效合成参数请求，28 个返回 401，匿名会话 200，登录缺 CSRF 返回 403。包括新增的两个复核操作。证据：`outputs/current-route-matrix-20261202/summary.json`；不当作认证后业务响应的全覆盖。

- 在线联调发送边界预检通过：固定合成任务通过正式 AsyncOpenAI 序列化与 HTTPX 内存传输，核对目的地址、请求字段、唯一文件工具 schema 和回执解析；未读真实密钥、未联网。复验报告：`outputs/online-model-preflight-20261202/summary.json`，不作在线通过凭证。

### 经授权的在线验收（2026-12-03）

本轮经用户明确允许，仅向 DeepSeek 官方服务发送固定合成任务、文件工具描述与必要模型参数。三框架独立 worker 经真实中央服务公共 HTTP/SSE 完成批准、拒绝、超时共 9/9；每项账本链和 SSE 重放一致，三个批准样本字节正确，拒绝/超时均未写入。报告：`outputs/b-live-authorized-20261203-002756.json`。启动所需的 python-dotenv/rfc8785 已由本机既有依赖补齐，未存储凭据。该报告通过公共接口操作者驱动；Vue 与同一批 SDK 的本地固定回复联调见前文，不能合并声称已完成 Vue+在线模型同一运行。实际语音读屏仍未签收。

当前交接：[完成清单](TemisGuard-v2.7_前端与成员A完成清单_2026-12-03.md) · [缺口清单](TemisGuard-v2.7_前端与成员A缺口清单_2026-12-03.md)。

### J-03 产品基线（2026-12-04 用户确认）

选择 `1A 2A 3A 4A 5A 6A 7A 8C`：以正常多轮 Agent 工作对话为默认首页，保留账本和治理入口。新建会话锁定框架、Skill 与授权目录；刷新、重新登录后恢复消息、工具与审批。原对话和审批队列均可处理同一审批，批准、拒绝或超时后在原对话显示结果，任何新工具调用独立过闸。首版支持停止当前轮，不撤销已完成动作；不要求暂停和恢复当前轮。工具卡展示判定、审批与结果，证据、时间线与回放按需打开。

交付门：三个框架全部验收，逐项验收写文件、删文件、命令与测试远端 Git 发布。普通场景为「写一份说明 → 对话内批准 → 修改刚才那份说明的标题 → 再按规则处理」，刷新后仍可追问，工具调用均可追溯。SQLite v4 已加入持久化会话和轮次绑定，升级与绑定两项测试通过；尚未接入对话 API、历史上下文、审批续接或 Vue 首页，不计为功能完成。

### 三框架真实会话浏览器联验（固定本地模型回复）

PowerShell 7：`& scripts/verify_ui_central_local.ps1 -Conversation -SdkFramework <框架名>`。三个框架分别接真实 Vue、中央服务和原生 SDK 进程，未拦截浏览器请求。首轮在原对话内批准前无文件，批准后核对实际文件字节；第二轮返回固定文字，刷新后恢复同一会话及两轮独立运行链接。证据：`outputs/ui-a-closed-20261204-{131303,131318,131329}/browser/conversation-smoke.json`，分别对应 openJiuwen、LangGraph 和 OpenAI Agents SDK。此项仅关闭真实服务与 SDK 的基础接线验证；未证明模型理解前文，未发送历史到外部，也未覆盖删文件、命令、测试 Git 发布或语音读屏。

### 四类工具 × 三框架对话验收（本机）

沿用 `-Conversation -SdkFramework` 路径，在每个框架的独立实例内以同一会话执行五轮。真实中央服务记录四次工具完成：写文件准确落盘、先批准后删除同一合成文件、只读 `git --version` 返回实际版本、本机测试裸仓库的 `review` 分支等于被批准发布的合成提交。Git 未使用外部远端；模型使用固定本地回复、没有浏览器请求拦截。证据分别为 `outputs/ui-a-closed-20261204-{131521,131540,131555}/browser/conversation-smoke.json`。此证据验证 12 个受控工具执行场景，不替代在线模型理解前文、真实网络远端发布或语音读屏。

### 对话合入后的回归

`pytest -q tests/platform tests/test_c_ui_readonly.py`：210 通过、1 跳过；`npm --prefix ui run typecheck` 和 `npm --prefix ui run test` 通过，172 单测通过。全量前端隔离快照在 `outputs/ui-chat-verify-20261204-131717`，A 的锁定三轮在 `outputs/a-chat-freeze-20261204-131738`，尚待终态。此阶段不重复发外部模型请求。

- 三框架追加真实浏览器取消闭环：同一会话在待审批删除时点击停止，中央服务和原生 Worker 确认取消，原文件字节不变，审批变为已取消且无批准入口。随后原会话的新轮次可按独立审批删除、执行诊断、发布到隔离裸库。证据：`outputs/ui-a-closed-20261204-{131924,131955,132012}/browser/conversation-smoke.json`；固定回复，不联网。

- 锁定回归首轮捕获到新增会话契约未登记在测试索引（失败 1 项，不是功能测试失败）。已补 `tests/contracts/index.json` 到会话 API / 存储验收测试的映射，8 项针对性测试通过。重跑三轮使用 `outputs/a-chat-freeze-20261204-132232`，原失败报告留存。3 个 Windows 条件跳过已在跳过登记中列明，不将其改为通过。

- 三框架追加真实浏览器审批负例：拒绝和自然超时各一轮，保留文件且没有 EXEC_FINISHED，审批显示正确终态。openJiuwen：`outputs/ui-a-closed-20261204-132122/browser/conversation-smoke.json`；LangGraph：`outputs/ui-a-closed-20261204-132219/browser/conversation-smoke.json`；OpenAI Agents SDK：`outputs/ui-a-closed-20261204-132434/browser/conversation-smoke.json`（单独复跑通过；并行门禁期间首次在后续工具轮提交遇到一次 422，未将首次算通过）。

- 前端会话合入门禁 `outputs/ui-chat-verify-20261204-131717/verify.log` 已 exit 0：类型、Lint、契约、172 单测、生产构建与体积预算、126 浏览器用例及现有七页四档性能通过。该性能矩阵未包含新增对话页；三轮冻结重跑首轮 1060 通过、3 登记跳过、固定用例身份一致，后两轮待终态。

- 新对话页四档实测：以真实 Vue、中央服务与 openJiuwen 本地夹具，1440/1024/390/320 px 审批可见、无横向溢出；320px 用 Space/Tab/Enter 完成批准，工具成功记账。截图与辅助功能树见 `outputs/ui-a-closed-20261204-133036/browser/conversation-approval-accessibility.json` 同目录。真实语音仍未验证。锁定回归第二轮同样 1060 通过、3 登记跳过。

### 终态：对话冻结回归与在线单次批准

- Python 3.12 锁定回归最终 PASS：`outputs/a-chat-freeze-20261204-132232/summary.json`，三轮每轮 1060 通过、3 登记跳过；源码及同一组 1063 nodeid 均一致。
- 经此前固定合成任务的授权，补证 LangGraph 与 OpenAI Agents SDK：真实 Vue 发起独立单次运行，在线 DeepSeek 产生文件工具调用，在页面批准、核对文件、关账并导出，同一运行各一条 EXEC_FINISHED。回执 `outputs/ui-a-closed-20261204-{133336,133352}/browser/browser-smoke.json`。加上此前 openJiuwen，三框架均有 Vue + 在线单次批准证据。在线拒绝/超时已有 HTTP/SSE 的独立证据，不声称均在真实 Vue + 在线模型同一运行测试。无会话历史外发。

### J-01 关闭：三框架 Vue 单次在线负例

沿用已获准的固定合成写文件任务，真实 Vue、中央服务、SDK worker 与在线 DeepSeek 追加六个独立运行。拒绝和自然超时各三次：页面展示对应审批结果与失败轮次，文件始终不存在；决策时间线精确为 GATE_DECIDED、ASK_REQUESTED、ASK_ANSWERED，无实际执行事件。拒绝证据：`outputs/ui-a-closed-20261204-{133556,133612,133624}/browser/browser-smoke.json`；超时证据：`outputs/ui-a-closed-20261204-{133636,133720,133803}/browser/browser-smoke.json`，各按 openJiuwen、LangGraph、OpenAI Agents SDK 排序。加上三个单次批准场景，J-01 关闭。J-03 的在线多轮历史不在此次授权或验收范围，仍未关闭。

### 剩余验收取证口径

- **J-03 普通追问：**首轮要求记住当场生成的合成标记；刷新后只问“刚才的标记是什么”，追问请求不得重复该标记。要求模型回复与标记完全一致。并行创建另一会话、原样追问，另一会话不得回复该标记。不得用固定模型脚本预置答案。
- **J-03 工具追问：**首轮经审批创建随机命名的合成 Markdown 文件，刷新后只说“把刚才创建的文件标题改成验收通过”。核对第二轮意图命中首轮文件路径、审批前文件字节不变、审批后只有标题变化；对照同会话下两个 run ID 及第二轮决策链。三框架分别记回执，不以单轮通过代替。
- **远端 Git：**验收只使用专用测试仓库与指定分支。记录发布前后远端 ref、审批意图中的目标与提交 SHA；通过独立远端读取核对 ref 更新至预期 SHA。现有本机裸库结果不得用于关闭此项。
- **J-02：**本机确认 Narrator 可执行文件版本为 10.0.26100.8457，检查时未发现 Narrator 进程。人工签收以实际听到的播报为证；新增覆盖对话内的等待审批、批准后继续、拒绝和自然超时，不以辅助功能树代替。

### 2026-12-11 分支复核：上下文已接入，在线签收仍开放

- 本地 `3cc9830` 包含 `5f422e2` 的历史上下文接线。历史隐私阻断和发送顺序用例见 `tests/platform/test_b_file_worker.py`；该用例模拟模型客户端，不用于证明模型能理解上文。J-03 的普通追问、跨会话隔离和带审批的文件追问仍按上一节分别取证。
- 已查阅 `outputs/a-review-20261208-r7/summary.json`：Python 3.12 锁环境、三轮、1092 个收集项，报告为 PASS；结论限定于该报告记录的源码指纹和 core 测试范围。
- 已查阅 `outputs/b1-controls-20261208-r3/report.json`：24/24，provider 为 deterministic-fixture。该报告不是跨轮在线模型或网络 Git 的回执。
- 语音读屏、网络 Git、跨轮在线三框架验收仍未签收。冻结回归、辅助功能树、本机 Git 裸库和固定模型结果各自保留，不替代这三项。
- 平台复验：受限 Windows 进程加载 `cryptography` 的 Rust DLL 失败；使用同一 `.venv-m0-current-api` 在正常 Windows 进程中，保留中央服务测试夹具，执行 `python -B -m pytest -q -p no:cacheprovider tests/platform/test_agent_conversation_api.py tests/platform/test_agent_conversation_storage.py tests/platform/test_b_file_worker.py`（`PYTHONPATH=src`），29 项通过、1 条依赖弃用提醒，无在线模型请求。此结果包含此前因夹具未加载而未运行的审批幂等和意图回执两项；不关闭在线验收。
- 同环境扩大复验至 `python -B -m pytest -q -p no:cacheprovider tests/platform tests/contracts`：退出 0，360 通过、1 跳过、1 条依赖弃用提醒，耗时 73.68 秒。此为本机平台及契约回归，不是在线模型、语音或真实网络 Git 验收。
- 当前本地源码 `3cc9830` 的完整 `tests` 目录独立复跑：同一 Python 3.12 环境执行 `python -B -m pytest -q -p no:cacheprovider tests`（`PYTHONPATH=src`），退出 0，1089 通过、3 跳过、1 条依赖弃用提醒，耗时 145.88 秒。本次为单轮复验，不替代原有三轮冻结报告。
- 同版本前端完整门禁 `npm run verify --prefix ui` 在正常 Windows 进程退出 0：类型、代码与样式检查、契约、173 单测、生产构建、体积预算均通过；Playwright 128 项通过（7.6 分钟），生产八页面四档性能 1 项通过（24.4 秒）。浏览器门禁的夹具结果不替代实际语音或真实模型验收。
- **工具追问存在一处实现缺口，不只是待实测。** `conversations.py` 的 `_tool_names` 和历史装配只保留用户原文、助手正文与工具名，不保留工具独立选定的目标路径。若首轮由 Agent 自行命名文件，首轮原文和回复都没说出路径，下一轮仅凭历史无法可靠定位。验收必须有这个反例，不能因用户首轮已写明路径而判定通过。后续设计应明确哪些结果引用可用于同会话指代、哪些可发送给模型；未确认前不把工具参数或结果加到外部请求。
- **保留文件正文是独立验收条件。** 三框架共享的 `workspace_tools.OPERATIONS` 提供整文件写入，没有读取文件或定点编辑的操作契约；受控命令仅支持诊断查询。即便能解析上轮文件路径，也不能依赖模型重写时恰好复现正文。验收样本应含不在提示词或历史里的正文，并断言修改只影响指定标题。可评估由本地受控工具执行定点编辑，不要求把正文发送给模型。

### 跨轮文件指代与定点编辑：本地实现及回归

- 新的 `edit_markdown_title` 复用 `file_write` 决策类。模型选择 `@previous-markdown` 时，中央服务根据同会话早先完成轮次的成功结果及参数快照定位候选文件，本地 worker 在提交审批前换成真实路径；新增引用不会把路径或正文附入模型历史。缺少安全可用的引用时不调用工具。执行器只改变 Markdown 开头一级标题。
- 平台和适配器用例分别验证同会话路径、跨会话隔离、审批前无许可、批准后正文不变并记账、拒绝不执行。修改后的 Python 3.12 本机全量 `tests` 单轮复验：退出 0，1100 通过、3 跳过、1 条依赖弃用提醒，145.12 秒。
- 上面两条实现缺口在本地代码已处理；它们对应的三框架真实在线追问及浏览器审批复验仍待签收。真实语音和网络 Git 发布也未签收。
- 本地浏览器跨轮复验已通过：`scripts/verify_ui_central_local.ps1 -Conversation -SdkFramework <框架名>` 在真实 Vue、中央服务和原生 SDK 进程上先创建由 worker 选定路径的文件，刷新之后在原会话发送不含文件名的追问，批准前文件字节未变，批准后只改标题。三框架两轮回执见 `outputs/ui-a-closed-20261212-{113257,113419,113511}/browser/conversation-markdown-smoke.json`，依次为 openJiuwen、LangGraph、OpenAI Agents SDK。模型是固定本地夹具，不关闭线上模型理解验收。
