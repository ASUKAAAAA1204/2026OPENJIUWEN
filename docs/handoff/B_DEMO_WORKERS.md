# TemisGuard 三框架文件审批联调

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

## 锁文件与制品来源

- LangGraph `1.2.22`、OpenAI Agents SDK `0.25.0` 及其联合依赖已固化到
  `requirements/m2-frameworks-py312.lock.txt`（来源：M0 的 61 项安装清单）。
- openJiuwen `0.1.20.post1` 使用 `requirements/m0-jiuwen-py312.lock.txt`。该制品
  当时如何获取（wheel、私有源或本地缓存）**没有记录在本仓库**；复验需要现成
  venv，干净环境无法据此重建。补齐来源后才能在 CI 复跑三框架在线脚本。

## 团队接入

- D 在本机平台配置中按 `configs/platform.example.toml` 设置解释器路径、启用相应 worker 和 `server.start_workers`，在启动中央服务前设置 `MODEL_ENV_FILE` 为本机配置文件的绝对路径。前端沿用已有的创建运行、执行事件流、审批应答和审计详情接口。用一个新的任务编号走一遍页面，检查同意后文件出现、拒绝或超时后文件未创建。默认 Docker 镜像还需另行配置 worker 环境才能演示实时模型。
- A/C 可用报告中的运行编号、决策编号及参数摘要核对样本结构。在自己启动的实例上重跑能得到新的样本；需要将本机审计数据提供给独立校验时，在同一实例内导出。报告里的批准样本包含文件 SHA-256，账本输出摘要另行绑定工具结果快照，两者校验的对象不同。
- 三个生产适配器已注册写入和删除，平台协议层已能记录 11 类决策。B 接下来要补齐每个框架的直接阻断、参数改写和执行异常实测，以及命令、网络、Git 与委派的受控接入。B/C 的至少 100 次 shadow 运行与人工标注需另行采集。上述文件测试使用预设任务和程序化审批，用于 M2 执行控制验证。
