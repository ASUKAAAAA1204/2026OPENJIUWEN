# 天序明衡 TemisGuard

> 让每一次运行都有据可查。

给智能体（Agent）的执行过程留下可被第三方独立复算的账，并在账本事实上标出证据缺口。

2026 华为云 openJiuwen 创新大赛参赛项目 · 规格版本 v2.7

---

## 1. 它解决什么问题

AI 编程智能体已经能自主改代码、跑命令、提交仓库。但一次运行结束后，有两类信息仍然说不清：

- **做过什么，凭什么做的**：依据散落在日志里，日志可被改写、可被清理，第三方无法确认记录是否被动过。
- **结论够不够扎实**：结论背后的证据缺了哪一环、缺了几处、累计欠了多少，没有计量口径。

TemisGuard 在智能体执行的关键节点采集事实，把事实固化成账，再在账上计算缺口。

## 2. 核心能力

| 能力 | 输入 | 输出 | 回答的问题 |
| --- | --- | --- | --- |
| Agent 行为可审计 | 工具调用前的意图、执行后的结果 | 只可追加的账本、内容指纹链、可独立复算的证据包 | 做了什么、依据是什么、结果是什么、有没有被改动过 |
| 决策不确定性标记 | 账本内事实、策略表声明 | 三类标记、传播结果、不确定债务 | 证据是否足够、缺口在哪里、累计欠了多少 |

两者互为依据：可审计提供事实，标记在事实之上计算缺口。缺少事实，标记没有挂载对象；缺少标记，事实无法判断是否足够。

判定与执行策略（决策门）是接入手段，作用是决定账本「依据」一栏写入什么内容，不构成独立能力。

## 3. 设计要点

**意图先于动作。** 工具调用前写入意图记录（依据、参数摘要、白名单版本），执行后追加结果记录。两条记录以内容指纹首尾相连。

**账本自包含。** append-only、逐行内容哈希、首尾成链、写入前脱敏。OpenTelemetry 只作 trace 弱引用；删掉链路日志后，账本仍可逐条复算。

**三类标记。**

| 标记 | 含义 |
| --- | --- |
| `NO_EVIDENCE` | 决策缺少支撑证据 |
| `SOURCE_CONFLICT` | 多个来源给出不一致的事实 |
| `SPEC_MISMATCH` | 实际参数与策略表声明不一致 |

标记按 high / mid / low 标注，沿依赖边向下游传播。原始等级不因跳数降低，衰减只作用于下游影响呈现。

**不确定债务。** 未消解的标记计入债务，权重取等级值：high 3、mid 2、low 1。每条债务关联一个决策、一种标记类型、一个权重、一个状态，以及消解时引用的证据。补证、统一来源、修正参数并重新过闸分别消解三类标记；消解只追加状态，原始条目保留。单次运行债务值达到策略表阈值时进入复核队列。

**决策门。** `ALLOW` / `ASK` / `DENY` / `REWRITE` 四种判定，ASK 超时对高危动作拒绝并标 `TIMEOUT`，低危可按配置放行。判定纯规则、不联网、不调用模型，P95 低于 50ms。

## 4. 运行链路

```mermaid
flowchart LR
    H[工具调用钩子] --> I[意图记录]
    I --> G{决策门}
    G -->|ALLOW / REWRITE| E[执行]
    G -->|ASK| M[人工确认]
    G -->|DENY| X[拒绝入账]
    M --> E
    E --> R[结果记录]
    I --> L[(账本)]
    R --> L
    X --> L
    L --> K[标记引擎]
    K --> D[不确定债务]
    D --> S[8 项读数]
    S --> P[发布闸 / 复核队列]
```

## 5. 仓库现状

| 项 | 状态 |
| --- | --- |
| 产品规格 | v2.7 已冻结，16 页 PDF |
| 后端代码 | v2.7 中央服务已实现；旧 ARS 流水线保留兼容。B 的 `engine/v27/` 离线入口输出标记、债务、8 项读数与 Skill 聚合 |
| 运行文件评测 | 按新版分工由 C 提供 `scripts/c_v27_evaluate.py`，读取运行信息、事件流和证据内容，复用 v2.7 引擎输出标记、债务与八项读数 |
| M1 账本评测 | C 新增 `scripts/c_v27_ledger_evaluate.py`，只读消费 A 的 SQLite/签名导出包；sidecar 提供分析上下文；不完整债务映射明确报告 |
| 平台联调评测 | `scripts/c_v27_platform_evaluate.py` 消费平台库/JSONL，复算八项读数并核对导出绑定；规则 MATCH 不计事实复算成功；详见 [C 平台联调与 A 边界](docs/handoff/C_PLATFORM_PARITY_2026-11-28.md) |
| 管理计算 | C 新增 `evaluation/management.py`，提供版本快照/比较、显式规则的发布评估、显式费率卡的债务估价；真实服务授权与发布另需接线 |
| 债务模块 | B 的 v2.7 投影按 high/mid/low 加权、消解只追加；C 的 `ledger/debt_tracker.py` 仍为旧 CU 模型，持久化接线待联调 |
| 后端平台 | main 已合并 FastAPI 中央服务、SQLite 主账本、单写者队列、本地账号/CSRF、审批、SSE、导出与接口文档；三框架受控工具与 worker 原生委派已接入 |
| Studio UI | Agent 对话为默认入口，支持会话持久化、原位审批、停止当前轮与逐轮账本跳转；已完成轮次作为历史上下文随轮次下发。`npm run verify` 覆盖八页 × 四档性能。 |
| 测试 | 新增 Python core/SDK 两个独立 CI profile，各固定 nodeid 连跑三轮；平台 API 另有 `tests/platform` 与 `platform-api` CI job |
| 文档构建 | PRD PDF 与架构图均可由脚本重复生成 |
| ICT 3.2 | 证据换版重算引擎入库 `src/assurance_ledger/recompute/`，冻结输入与披露原件入 `fixtures/ict32/`，查阅页入 `ui/public/ict32/`；引擎契约与公开披露复算由 `tests/test_ict32_recompute.py` 覆盖 |

## 6. 口径迁移

仓库名与包名沿用早期名称 `assurance-ledger`，产品现名「天序明衡 TemisGuard」。规格与代码的差异集中在一处：

| 项 | v2.7 规格 | 当前代码 |
| --- | --- | --- |
| 审计对象 | 每个关键决策的意图与结果 | 每条 claim 与证据包 |
| 核心读数 | 运行读数 8 项，含不确定债务 | `/api/v27` 已实现八项读数；旧 `/api/ars` 保留兼容 |
| 债务定义 | 三类标记按 high 3 / mid 2 / low 1 加权 | v2.7 平台已按标记加权；旧 `ledger/debt_tracker.py` 仍为 CU 模型 |
| 门禁依据 | 策略表 + 三类标记 | 策略表四值判定 + 旧 ARS 阈值兼容 |

迁移按 PRD §10 验收项推进，逐项把代码对齐到 v2.7。README、PRD、架构图、PPT 四份材料使用同一套口径。

## 7. 快速开始

### 后端

本地运行 B 的 v2.7 合成样例（无模型密钥、无网络调用）：

```bash
python scripts/b_v27_demo.py --output outputs/b_v27_demo/report.json
```

债务初始 6 条、权重 11；消解 3 条后剩余 3 条、权重 5，原始事件保留。接口和接入边界见 [B v2.7 契约](docs/api/B_V27_CONTRACT.md) 与 [本轮交接](docs/handoff/B_v27_R1_2026-11-11.md)。

C 的运行文件评测入口（下例仍为合成数据，可替换三个输入文件）：

```bash
python scripts/c_v27_evaluate.py --run fixtures/c_v27/run.json --events fixtures/c_v27/events.jsonl --evidence fixtures/c_v27/evidence.json --expected fixtures/c_v27/expected.json --output outputs/c_v27/report.json
```

样例包含三类标记，债务权重从 6 变为 5；报告保留消解前后状态与事件。`--expected` 可省略；回放结果消费上游事实，证据校验限于内容哈希。文件字段、退出码、历史续算及联调边界见 [C 评测说明](docs/handoff/C_V27_EVALUATOR.md)。

C 的 M1 账本输入及回归基线（输入文件由调用方提供）：

```bash
python scripts/c_v27_ledger_evaluate.py --context context.json --database ledger.db --output outputs/c-ledger.json
python scripts/c_v27_ledger_evaluate.py --context context.json --bundle exported-bundle --public-key trusted-public.pem --output outputs/c-bundle.json
python scripts/baseline/c_regression.py --profile core --require-lock --rounds 3 --output outputs/c-core-new
```

安装对应的 A 依赖锁后运行基线；SDK 用独立环境与 `--profile sdk`。M1 报告的链/签名校验不替代 Gate 回放，Risk/Skill 元数据来自显式上下文，typed debt 无法无损导入时退出 3。字段、管理计算 API、失败归因和待联调边界见 [C M1 与基线交接](docs/handoff/C_V27_M1_AND_BASELINE.md)。

```bash
python -m pip install -e ".[dev]"
```

### v2.7 中央服务（main）

```bash
python -m pip install -e ".[dev,api,ledger_crypto]"
cp configs/platform.example.toml configs/platform.toml   # 按环境修改
python scripts/migrate_db.py --config configs/platform.toml
python scripts/create_admin.py --config configs/platform.toml
python scripts/run_platform.py --config configs/platform.toml --no-workers
```

- 公共接口文档：[reference.md](docs/api/generated/reference.md)、[OpenAPI](docs/api/generated/openapi-v27.json)、[SSE Schema](docs/api/generated/events.schema.json)
- 平台测试：`python -m pytest -q tests/platform`
- 接口文档生成：`python scripts/export_openapi.py`
- openJiuwen、LangGraph 和 OpenAI Agents SDK 已接入受控工具与 `delegate_task` 原生委派。要在网页上实际申请和审批一次文件写入，请按[发布说明工作台示例](examples/openjiuwen-release-note/README.md)启动 openJiuwen worker。[三框架验证记录](docs/handoff/B_DEMO_WORKERS.md)

跑一次真实运行（调用 DeepSeek，温度 0，读取 `fixtures/source/` 的行情快照，产出编译判定、日报、claim 与用量）：

```bash
# 需要 pandas 与 openai
pip install pandas openai
set DEEPSEEK_API_KEY=你的密钥
python scripts/run_daily_agent.py
```

输出写入 `fixtures/runs/`：`s0_compile.json`、`report.md`、`claims.json`、`meta.json`。

### 文档构建

```bash
# 重新生成 PRD v2.7 PDF（需 markdown、pypdf、reportlab，脚本内指定 Chrome 路径）
python build/prd/build_pdf.py

# 重新生成架构图 SVG 与 PNG
python build/design/gen_arch.py
```

### Studio UI

根目录已包含 Studio 源码，工作台经中央服务接口接入：

```bash
cd ui
npm install
npm run dev        # 本地开发
npm run build      # 产出 dist/
```

### ICT 3.2 证据换版复算

财报复核场景的独立入口。原年报更正后，按证据坐标（发行人、报告年度、口径、报表、科目、期间、币种）定位原表，把新金额代回原门槛重算，输出「结论翻转 / 依据更新 / 需人工核对」三分类清单。只登记待复核项，不通知真实人员、不改原判、不发审批或支付指令。

```bash
# 引擎契约测试（跨平台；adapter 的 POSIX 断言在 Windows 上跳过）
python -m pytest tests/test_ict32_recompute.py -q

# 公开披露复算：读取 fixtures/ict32 的原表与更正公告，输出 event.json / review.json
python -B scripts/ict32_case.py
```

引擎在 `src/assurance_ledger/recompute/`，冻结输入与四份披露 PDF 在 `fixtures/ict32/`，前端静态页在 `ui/public/ict32/`，P1 源码夹具在 `tests/data/ict32/`。浏览器竞态测试另需 Chromium：`python -B scripts/ict32_session_test.py`。验收级九组复跑脚本需私有交付树，见 [ICT 3.2 交付说明](docs/ICT-3.2/交付说明.md)。

## 8. 目录结构

```text
docs/
  prd/          PRD v2.7（Markdown + PDF）
  design/       架构图 SVG / PNG
  ppt/          创意提交 PPT
  plan/         整改计划
  reviews/      评审记录
  reference/    大赛资料
  ICT-3.2/      ICT 3.2 参赛材料、交付说明与交付包索引
  PROGRESS.md   进展记录（追加式）
src/assurance_ledger/
  core/         数据模型：claim / evidence / rule / ledger_entry / ars / cost
  schemas/      接口契约 C1–C13 校验
  rail/         S2 采集与成本
  engine/       规则编译、评分、改造方案
  ledger/       证据包、检查、账本、债务台账；v2.7 单写者/迁移/导出
  api/          FastAPI 中央服务、SSE、内部 worker API
  auth/         本地账号、会话、CSRF、RBAC、限流
  runs/         run/turn 生命周期、意图/Gate、审批、断言
  policy/ gate/ 策略目录与四值判定
  readings/     八项读数、债务、回放、管理计算
  workers/ adapters/  worker 守护、内部协议、三框架适配入口
  recompute/    证据换版重算引擎（impact_rules / adapter / selftest）
scripts/        run_daily_agent / measure_ars / fetch_source / generate_sbom / ict32_case
tests/          旧 ARS 与 v2.7 计算回归；test_ict32_recompute 覆盖 3.2 引擎契约
ui/             Vue Studio 源码与测试；public/ict32/ 为 3.2 只读查阅页
build/
  prd/          PRD PDF 构建
  design/       架构图构建
fixtures/       行情快照、真实运行产物；ict32/ 为 3.2 冻结输入与披露原件
```

## 9. 文档入口

- [PRD v2.7](docs/prd/PRD-v2.7.md) — 定位、目标、功能、契约、指标、验收
- [架构说明](docs/架构.md) — 系统上下文、分层、运行时序、账本与部署
- [PRD PDF](docs/prd/TemisGuard-PRD-v2.7.pdf)
- [架构图](docs/design/temisguard-architecture-v3.svg)
- [创意提交 PPT](docs/ppt/ThemisGuard_创意提交_v0.2.pptx)
- [ICT 3.2 交付说明](docs/ICT-3.2/交付说明.md) — 复现入口、私有树边界与 Linux 扩展
- [ICT 3.2 交付包索引](docs/ICT-3.2/BUNDLE-INDEX.md) — 39 件交付包的去重摘要与提取位置
- [进展记录](docs/PROGRESS.md)

## 10. 技术依赖

| 依赖 | 性质 |
| --- | --- |
| openJiuwen 0.1.20.post1 | 载体，唯一指定版本的硬依赖 |
| 工具调用前钩子 / Hook 分发器 | 接入点，决定能采集到的字段 |
| 追加写入数据库 | 账本介质，永久保留、不允许丢失 |
| OpenTelemetry | 弱引用，链路数据默认保留 7 天，可丢弃 |
| Python 3.10+ / Vue 3 | 运行环境 |

判定路径不依赖 OTel 导出器、不依赖网络、不依赖模型推理。

## 11. 许可证

Apache-2.0，见 [LICENSE](LICENSE)。
