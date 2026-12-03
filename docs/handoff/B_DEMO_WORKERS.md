# TemisGuard 三框架工作区工具与审批联调

2026 年 11 月 26 日，基于 `backend@f21b0df`。B 接入了三个框架正式启动时使用的适配器。用户提交写文件任务后，DeepSeek 生成工具名称、参数和调用编号，框架通过已注册的工具向中央服务请求执行。审批人同意后，工具在本次运行的工作目录写文件，中央账本保存执行结果。拒绝或超时会结束这一轮。

## 11 月 26 日的写入复验

| 框架 | SDK 版本 | 批准 | 拒绝 | 等待 30 秒 |
| --- | --- | --- | --- | --- |
| openJiuwen（ReActAgent + LocalFunction） | 0.1.20.post1 | 写入指定字节 | 文件未创建 | 文件未创建 |
| LangGraph（StateGraph + ToolNode） | 1.2.22 | 写入指定字节 | 文件未创建 | 文件未创建 |
| OpenAI Agents SDK（Runner + function_tool） | 0.25.0 | 写入指定字节 | 文件未创建 | 文件未创建 |

这 9 次使用 DeepSeek 官方服务 `deepseek-flash` 和同一套真实后端，由平台启动三个独立 worker 进程。验证脚本通过登录会话创建任务，订阅执行事件，通过公开审批接口应答，并读取磁盘文件和审计记录。超时场景由服务端计时。9 次审批出现时文件都尚未创建，9 次账本哈希链均通过校验，同一请求重新连接后均读回相同的事件。3 次批准的文件通过字节比对，另 6 次的账本均无开始或完成执行的事件。原始结果见[逐次复验记录](../reviews/baseline/b-demo-workers-20261126.json)。

## 11 月 29 日的删除复验

现在三个正式 worker 均可接收单文件删除请求。例如先在演示工作区创建一个专用文件 `demo-draft.txt`，然后在工作台输入「删除工作区中的 demo-draft.txt」。审批弹出时文件仍在，中央服务核对工具名、决策类别和路径的参数摘要。批准后 worker 才删除文件并记录执行结果。目录、链接别名和不存在的文件均无法作为成功删除交付。

| 真实框架 | 批准 | 拒绝 | 等待 30 秒 |
| --- | --- | --- | --- |
| openJiuwen | 指定文件消失 | 原文件保留 | 原文件保留 |
| LangGraph | 指定文件消失 | 原文件保留 | 原文件保留 |
| OpenAI Agents SDK | 指定文件消失 | 原文件保留 | 原文件保留 |

9 个不同组合分三批复验，使用 DeepSeek 官方服务和平台现行策略。6 个拒绝或超时样本中，文件的字节摘要和修改时间均与初始值相同，账本也没有执行事件。3 个批准样本的账本均有且只有一组开始和完成事件。验证器随后在同一路径放入新的测试文件，再以同一请求重连，3 个新文件都保留。所有样本的事件重放一致，账本链校验通过。报告中的文件摘要来自验证器在磁盘上的观测。[逐次结果与首次失败记录](../reviews/baseline/b-delete-workers-20261129.json)

首批 openJiuwen 的一次批准任务仅收到 `turn_failed`，在发出工具意图前结束，单独重跑通过。另用临时平台独立复现了相同表现的一条路径，供 A 核对。用 `tests/platform/conftest.py` 的 `platform.start_turn(run_id)` 创建任务，在 `platform.claim()` 前立即调用 `runs.execution.recover_stale_turns`。基线 `65be445` 上，刚创建的任务从 `starting` 变成 `unknown`，两次读出的 `worker_id` 都为空。首批记录没有保存失败消息，无法据此确定该次失败原因。

## 11 月 29 日的执行控制复验

以下六项分别在 openJiuwen、LangGraph、OpenAI Agents SDK 中通过。每一项都由真实 DeepSeek 生成工具请求，由独立 worker 向中央服务申请执行。测试把策略只装入自己的临时数据库。默认策略和团队的演示数据继续由各自实例管理。

| 给助手的任务 | 期望结果 | 如何确认 |
| --- | --- | --- |
| 覆盖工作区中的草稿，策略设为直接拒绝 | DENY | 文件字节与修改时间保持原值，账本只有判定，没有开始执行 |
| 查询 Python 版本，策略设为允许 | ALLOW | 命令返回实际版本和退出码 0，账本记录一次开始、一次完成 |
| 强制推送测试分支，策略要求去掉强推 | REWRITE → ALLOW | 原参数含 `force=true`，改写后的摘要匹配实际执行证据；临时目标仓库收到审批前锁定的提交，回执的 `force` 为 `false` |
| 向指定接收端发送通知并批准 | ASK → 批准 | 审批前接收数为 0，批准后本机 HTTP 服务收到一次，返回 204；重连后没有再次投递 |
| 删除草稿，审批期间文件已被移走 | ASK → 批准 → 执行失败 | 账本只有一次 `EXEC_FAILED`，没有成功回执；移走的文件仍保有原内容 |
| 在删除审批期间取消运行 | ASK → 取消 | 审批状态与本轮终态均为已取消，文件保留，没有开始执行。当前中央决策时间线止于 `ASK_REQUESTED` |

上述 18 个组合均检查账本链和重连后的事件与副作用。另有 3 个在线任务，每个框架一个，同一运行连续执行三段、续跑两次。前两段拒绝删除，第三段批准，最终只删除一次。三段的轮次、决策和审批编号各自独立。三段试验从公开的续跑入口发起，进程崩溃恢复另由 A 验证。[逐次结果、批次和失败记录](../reviews/baseline/b-m2-workspace-controls-20261129.json)

并发复验在每个真实 SDK 的适配器回调中同时挂住 10 个任务，故意复用同一个模型调用编号，再一起放行。三个框架各生成 10 个独立决策，文件只落在各自工作目录。该项使用固定模型响应和测试许可。纯 Gate 基准顺序判断 2,000 次默认写文件策略，测量范围为规则计算，详见同份报告。

## 在自己的电脑复验

需要 Python 3.12、项目源码、可访问 DeepSeek 官方接口的网络和本地配置好的 Key。密钥放在未提交的 `.env`，其中设置 `DEEPSEEK_API_KEY` 和 `DEEPSEEK_MODEL=deepseek-flash`。从仓库根目录运行下面的 PowerShell 示例。

```powershell
py -3.12 -m venv .venv-b-central
.\.venv-b-central\Scripts\python.exe -m pip install -r requirements/m1-ledger-py312.lock.txt

py -3.12 -m venv .venv-b-jiuwen
.\.venv-b-jiuwen\Scripts\python.exe -m pip install -r requirements/m0-jiuwen-py312.lock.txt

py -3.12 -m venv .venv-b-frameworks
.\.venv-b-frameworks\Scripts\python.exe -m pip install -r requirements/m2-frameworks-py312.lock.txt

.\.venv-b-central\Scripts\python.exe scripts/verify_b_demo_workers.py `
  --env-file .env `
  --openjiuwen-python .venv-b-jiuwen/Scripts/python.exe `
  --framework-python .venv-b-frameworks/Scripts/python.exe `
  --output outputs/b-demo-check.json
```

脚本为本次测试创建临时账号、数据库和工作目录。默认最多发起九个模型请求，任一组失败就停止后续组。输出使用新文件名。只想复验主场景时，在命令末尾加 `--frameworks jiuwen --cases approve`，只产生一个模型请求。三框架的其他两项复验可用 `--cases reject timeout`。

复验删除时，在同一条命令加 `--tool delete_file`，并将 `--output` 改为 `outputs/b-delete-check.json`。脚本会给每项测试准备独立文件，等待真实 worker 注册后再开始，超时由中央服务计时。省略 `--tool` 仍会运行写入复验。

若只想检查代码，可跳过模型 Key，使用固定模型响应。下面的命令仍会启动真正的三个 SDK、中央服务和独立工作目录。运行前先按上面的命令装好三个环境。

```powershell
.\.venv-b-central\Scripts\python.exe scripts/verify_b_demo_workers.py `
  --model-source fixed --suite controls `
  --openjiuwen-python .venv-b-jiuwen/Scripts/python.exe `
  --framework-python .venv-b-frameworks/Scripts/python.exe `
  --output outputs/b-m2-controls-check.json
```

同一命令把 `--model-source fixed` 换成 `--env-file .env` 即可在线验证。六种控制每框架各用一次模型调用，`resume` 每框架用三次。可追加 `--frameworks jiuwen --cases rewrite` 只验证一次 Git 改写。使用 `--output` 时，脚本在首个失败组后保存结果。使用 `--evidence-dir` 时，各独立场景会继续运行，失败逐项记入报告。复跑前先查看失败发生在领取任务、等待审批还是执行工具。

测试 SDK 并发时，用该框架所在环境运行 `scripts/verify_b_sdk_isolation.py --framework "openJiuwen" --output outputs/b-jiuwen-isolation.json`，另两个框架名为 `LangGraph`、`OpenAI Agents SDK`。测量纯 Gate 使用中央环境运行 `scripts/bench_platform.py --mode gate --gates 2000 --output outputs/b-gate.json`。

## 11 月 30 日的离线演示证据

要核对本次 Demo，下载本分支，在项目的 Python 3.12 平台环境中执行下面两行。第一行解开证据包，第二行读取包内公钥和签名。整个过程可以断网，电脑上也无需配置 DeepSeek 或启动工作台。[本轮证据包](../reviews/baseline/b-demo-signed-20261130.zip)

```powershell
python -m zipfile -e docs/reviews/baseline/b-demo-signed-20261130.zip outputs/b-demo-review
python scripts/verify_b_demo_evidence.py outputs/b-demo-review --report-sha256 342648768b97207f1b0b418ac7512b8852b7ae2b5fe142d7ec13e90ff415d176
```

总共覆盖 **39/39 个不同的框架与场景组合、45 个决策、237 条账本事件**。本次在线调用使用 DeepSeek，三个 worker 分别是官方 openJiuwen `0.1.20.post1`、LangGraph `1.2.22` 和 OpenAI Agents SDK `0.25.0`。

| 要核对的行为 | 包内目录 | 实测结果 |
| --- | --- | --- |
| 申请写文件，分别批准、拒绝、超时 | `write/` | 三框架共 9 次，只有 3 次批准写入了文件 |
| 申请删除已有文件，分别批准、拒绝、超时 | `delete/` | 三框架共 9 次，6 次拒绝或超时保留原文件 |
| 拦截写入、批准后执行失败、允许版本查询 | `controls-first/` | 9 次有完整签名记录。首批另有 3 次 Git 用例在发出工具请求前结束 |
| Git 改写、通知、审批中取消、三段两次续跑 | `controls-next/` | 12 次通过，含重新执行的 3 次 Git 用例。逐次失败原因见首批报告，首批记录不足以确定根因 |

正常汇总会显示 `COVERAGE_COMPLETE`、`signed_exports: 39`、`incomplete_batches: 1`、`reported_failures: 3`。同一场景跨批复跑按一次覆盖计数。首批单独验收会返回 `INCOMPLETE`。用例使用预设任务和程序化审批，M5 的真实使用与人工标注另行统计。

亲自读一例时，打开 `delete/report.json`，选 `framework` 为 `openJiuwen`、`case` 为 `reject` 的那一条。沿它的 `run_id` 进入同名目录，打开 `events.jsonl`，可按同一个 `decision_id` 找到 `GATE_DECIDED`、`ASK_REQUESTED`、`ASK_ANSWERED`。最后一条的 `result` 是 `reject`，这次运行的执行开始事件数为零。再对照报告里的 `initial_file_sha256` 和 `file_sha256`，能看到演示脚本在拒绝前后从磁盘读到了相同的内容。签名覆盖平台导出的事件和快照；文件、Git 接收端与通知接收端的实际观测保存在批次报告中。

以后生成新样本时，把上文的 `--output 文件名` 换成 `--evidence-dir 新目录`，仍可用 `--cases` 和 `--frameworks` 指定场景。脚本通过平台现有的授权导出接口取回每次运行的原始 JSONL 与检查点，将 `report_sha256` 打印到终端。把这个指纹随交接记录单独保存，收件人用相同的离线命令核对新目录即可。演示签名私钥只存在于此次验证的临时平台中。每个批次的公钥、报告和运行证据一起交付。

## 演示部署的工具配置

| 工具 | 部署时的设置 | 接受的请求 |
| --- | --- | --- |
| 写入、删除 | 平台配置中的授权工作区 | 工作区中的单个文件 |
| 诊断命令 | 随 worker 注册 | `python --version` 或 `git --version` |
| HTTP 通知 | 启动 worker 前设置 `TEMIS_WORKER_NOTICE_URL` 为确定的 HTTPS 接收地址；本机复验可用回环 HTTP | 一段通知正文，使用 POST 发送到登记地址 |
| Git 发布 | `TEMIS_WORKER_GIT_TARGETS` 登记目标别名及地址，同时在中央配置的 `git_allowed_remotes` 和 `git_allowed_branches` 中授权 | 将已存在的源提交普通推送到登记的分支 |

Git 的本机目标是授权工作根以外的裸仓库，远端目标使用 HTTPS 仓库地址。需要鉴权时，可在 worker 环境设置 `TEMIS_WORKER_GIT_AUTH_<目标别名>`（Basic 或 Bearer 请求头的值）。密钥由部署人本地配置。一次请求会先绑定源提交、目标与参数；分支随后有新提交时，实际推送仍使用已获准的提交。本轮外部效果均用临时裸库与本地接收端核对。使用团队指定的服务和测试远端验收时，再配置相应地址和权限。

## 锁文件与制品来源

- LangGraph `1.2.22`、OpenAI Agents SDK `0.25.0` 及其联合依赖已固化到
  `requirements/m2-frameworks-py312.lock.txt`（来源：M0 的 61 项安装清单）。
- openJiuwen `0.1.20.post1` 使用 `requirements/m0-jiuwen-py312.lock.txt`。GitHub 的 `sdk-py312` 作业使用该锁文件安装依赖并运行 SDK 基线；本页列出的 DeepSeek 在线测试由带本地模型配置的验证器执行。
- 官方 SDK 在全仓运行时产生 13 条弃用提醒。团队可在独立环境复验候选补丁；正式演示继续使用上面的版本。[构建步骤和双平台结果](../../requirements/patches/openjiuwen-0.1.20.post1/README.md)

## 12 月 2 日工作台复核

在 `main@2527e1d` 上，B 通过实际网页连接官方 openJiuwen worker 和 DeepSeek。开发者与评审分别登录后，开发者的审批队列返回 403，评审批准了同一个运行的请求，文件写入一次。另一次在页面拒绝，文件未创建。两次早期自动化调试错过了审批窗口，平台原始凭据均为系统超时，执行次数为零。可在[工作台演示证据包](../reviews/baseline/b-release-workbench-20261202.zip)中分别复核。本批按钮由浏览器程序点击，供 B 技术验收使用。

同一实例连续观察 30 分 15 秒，122 次就绪采样均正常。第 30 分钟，评审与审计账号同时重新登录，读到相同的两条运行记录，文件内容和修改时间保持一致。首次停止时，一个空闲 HTTP 连接使启动器等待超过 100 秒，随后人工停止了已结束全部任务的临时实例。本地启动器现根据审批窗口和平台停机宽限设置 HTTP 收尾期限，默认合计 35 秒。

修复后，重启实例、重新登录并导出同一笔批准记录，两次导出均通过验签。原始 JSONL 逐条比较，仅导出时间 `exported_at` 发生变化，两份文件因此各有自己的 SHA-256。审批、执行和正文保持一致，工具累计执行一次。此次复验结束后 24.9 秒服务正常退出。包内 `restart.json` 登记两次摘要，`approve/` 和 `restart/` 保存两份原始凭据。

- **A / B**　B 在 `6708bb4` 候选代码上用三个真实 SDK 和固定模型输入独立复跑。批准、拒绝共 6/6，导出 36 条事件。另对三个 SDK 分别在意图提交前让数据库写入失败，三次都没有进入工具，回滚后无决策、快照或审批残留，各保留一条待复核记录。固定模型复验的报告、公钥和原始导出在包内 `a-candidate/`。用 `python scripts/verify_b_demo_evidence.py <解压目录>/a-candidate/approval --report-sha256 ce45e08e18f76679e7eed167157c255126f084cbec34d7ac3ace54580edd65e4` 可独立验签。
- **B / D**　请用发布说明案例，各自从任务详情和审批队列核对同一运行编号、审批参数指纹和文件结果。B 已实测两名账号的权限边界，D 可在团队最终部署上复验操作说明和页面回执。
- **B / C**　这些脚本驱动的任务保留在 M2 技术证据中。M5 使用另行采集的真实任务及人工标签。正式父子委派和外部通知、Git 发布仍使用下方交接条件。

## 12 月 3 日联合复验与剩余工作

B 在隔离目录试合并工作台 PR #20（`7306fa5`）和含 C 的 PR #21 的主线（`26a48d7`）。本轮材料包括[三框架操作和复验步骤](../../examples/openjiuwen-release-note/README.md)与[签名证据包](../reviews/baseline/b-closed-workbench-20261203.zip)。本次公钥文件 SHA-256 为 `d9d6b0a8885b14a636cf8232974fe2b9c73f569d683d6fae933e92e40d03e2e5`。

| 验收项 | 结果与适用范围 |
| --- | --- |
| J-01 网页和在线模型 | 开发者通过新版 Vue 发起 9 个独立任务，三个原生 SDK 均连接 DeepSeek。开发账号访问审批队列均为 403。独立评审分别批准或拒绝，另等系统超时。3 次批准各执行 1 次，3 次拒绝与 3 次超时均执行 0 次。页上的请求编号、决策、参数摘要、文件和签名账本已逐笔核对。 |
| 关闭与复算 | 9 笔经网页关闭，60 条签名事件。逐笔核对版本接口、数据库及导出的 8 项读数，逐项相同。结论适用于每笔运行。9 笔均为写文件，技能汇总仍有最低类别数要求。 |
| 两笔调试尝试 | 第一笔批准后，旧脚本用了已改名的样式定位执行状态。第二笔关闭时返回 HTTP 409。两笔都写入一次，处于 open，单列在 `pilots/`。后续脚本按可见状态定位，并在关闭之前显式重读生命周期，使用当前修订号。 |
| 并发隔离 | 在同一联合版本、真实中央服务和三个 SDK 上使用固定模型输入。10 个不同文件操作同时在途（含排队），最多 3 个同时被领取，任务、决策、参数和文件一一对应，断流重读无重复执行。详见 `concurrency.json`。 |
| 进程恢复 | 单独在 A 的 `6708bb4` 用原版 `scripts/verify_a_worker_recovery.py` 测试实际写入后、报告前退出。三个框架分别在 3.120、3.337、3.245 秒内记录结果未知，各有 1 次副作用和 1 条待复核，重连无重写。初次启动曾在 30 秒等待期内未注册成功，随后 worker 自动恢复。详见 `worker-recovery-a.json`。 |

并发复验在仓库根目录运行。解释器变量与发布说明教程一致。

```powershell
& $central scripts/verify_b_concurrency.py --openjiuwen-python $jiuwen --framework-python $other --output outputs/concurrent-10.json
```

### 11 类决策的实际记录

`coverage.json` 列出 11 月 30 日的 39 笔、12 月 2 日的 4 笔和本轮的 9 笔在线任务。按运行编号与决策编号去重，仅统计签名账本中的 `GATE_DECIDED`，得到 52 笔任务、58 项决策。重新导出与重启只计原任务一次。执行前规则耗时取账本里的整数毫秒，升序第 56 个值为 1 ms，最大值 2 ms。平台向下取整，原始耗时的 P95 低于 2 ms。此样本达到 50 ms 目标。

| 账本分类 | 实测数量 |
| --- | --- |
| 写文件 | 22 次转人工，3 次拒绝执行 |
| 删除文件 | 24 次转人工 |
| 执行命令、网络写入、Git 发布 | 分别为 3 次放行、3 次转人工、3 次改写 |
| 策略决策、人工确认、委派、中止、关账、最终结论 | 各 0 条独立的 Gate 意图 |

人工审批凭据和 `RUN_CLOSED` 都有签名记录，但在当前口径下分别属于审批记录和生命周期事件。已验证的在线类别为 **5/11**。中央协议有 11 类及 `UNHOOKED` 的测试，线上尚缺未覆盖动作的独立样本。后续由 A/B/C 确认事件与白名单的对应关系，避免把一次写入的审批和关闭重复算作新决策。

### 需要队友确认的结果

- **D / A**　按本轮同编号证据复核 J-01。D 可在任务结束后自动刷新生命周期修订号，减少用户手动刷新。A 合入恢复实现后，在最终版本复跑故障用例。
- **C**　旧包中的导出保留原状态。新包 `previous/` 为 12 月 2 日四笔原任务在备份中关账后的导出，沿用原公钥。已有事件和快照逐条未变，每笔新增一个 `RUN_CLOSED`。两个包可以对照临时与最终读数，重导出不增加样本数。
- **B / C**　以上审批由程序操作。M5 首先约定样本构成、策略版本、人工复核人、误报分母及无标签处理，再对真实业务记录逐项保存运行编号、决策编号、策略建议、人工判定及理由。建议分别报告任务数和决策混淆计数。目标为至少 100 笔真实观察模式运行、误报率 ≤5%，另有 10 项防护样本中至少 8 项阻断或转人工。以上技术复验单独统计。

## 团队接入

- B 的本机工作台示例可直接用现有网页发起任务、审批和签名导出。评审可在点击前用预期文件名和正文计算参数指纹，也能用两名独立账号验证申请人与审批人的归属。操作说明及离线核对命令见[发布说明案例](../../examples/openjiuwen-release-note/README.md)。
- D 在本机平台配置中按 `configs/platform.example.toml` 设置解释器路径、启用相应 worker 和 `server.start_workers`，在启动中央服务前设置 `MODEL_ENV_FILE` 为本机配置文件的绝对路径。前端沿用已有的创建运行、执行事件流、审批应答和审计详情接口。用一个新的任务编号走一遍页面，检查同意后文件出现、拒绝或超时后文件未创建。默认 Docker 镜像还需另行配置 worker 环境才能演示实时模型。
- A/C 可以直接用上面的证据包复核 11 月 30 日的原始样本；更早的摘要仍可用作对照。在新实例重跑会生成新的导出。报告中记录的文件 SHA-256 来自磁盘读取，账本输出摘要绑定工具结果快照。
- 正式父子委派仍需 A 提供可由 worker 调用、绑定父决策且能防止重复创建的子运行接口。当前公开的创建接口使用用户登录会话，支持带 `parent_run_id` 创建子运行。B 可在 worker 接口就绪后完成原生委派实测。
- 团队提供受控测试远端与允许的分支后，B 可复验一次真实 HTTPS 发布。B/C 的 M5 仍需采集至少 100 次真实受控运行并由人标注。此页的预设任务和程序化审批仅计入 M2 验证。
