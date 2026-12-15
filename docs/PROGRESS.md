# Assurance Ledger —— 进度追踪

> 每次工作后**追加一条**，不覆盖。每条独立，有可验证产出。

---

## 进度约定

|字段|必填|说明|
|---|---|---|
|日期|是|YYYY-MM-DD|
|耗时|是|大致（如 2h）|
|内容|是|具体做了什么，**不超过 5 行**|
|产出|是|文件路径 / 命令结果|
|阻塞|否|如果有，写清楚是什么|
|下一步|是|要做什么|

## 总览

```text
PRD 冻结 ✅ → 骨架搭建 ✅ → W0 Rail spike ○ → W1 端到端 Demo ○ → PPT ○ → 提交 ○
```

---

## 条目

### 2026-10-29 下午 （2h）

**内容**：根据用户修正重写三份 PRD 的核心理解。原理解的根本偏差：把 ARS 当成链路上游步骤（实际是**两段 ARS 夹链路**）；把 Skill 当审计对象（实际是**审计原子对象=结论，Skill 是评分稳定单位**）。

**产出**：

- [PRD_主_保证账本v2.0_2026-10-29.md](file:///D:/CQUPT/self_file/competition/openjiuwen/docs/archive/PRD_主_保证账本v2.0_2026-10-29.md)（已归档） — §0.1 对象层级 / §0.3 时序图 / §3 用户锁定 / §5 核心概念 全部重写
- [PRD_审计就绪度ARS_v1.0_2026-10-29.md](file:///D:/CQUPT/self_file/competition/openjiuwen/docs/archive/PRD_审计就绪度ARS_v1.0_2026-10-29.md)（已归档） — §0 加三元组+三段时序 / §4 拆 ARS_d/ARS_r 分段 / 附录 A 计算示例拆段
- [PRD_可信可审计链路_v1.0_2026-10-29.md](file:///D:/CQUPT/self_file/competition/openjiuwen/docs/archive/PRD_可信可审计链路_v1.0_2026-10-29.md)（已归档） — §0 加交替关系图+每段审计对象表

**关键修正**：

1. ARS 真实坐标是 `f(skill_version, model, data_profile)`，报告必须带三元组
2. ARS_d（L+C）跑之前就能出 → 设计闸；ARS_r（R+D+F）跑完证据后出 → 发布闸
3. 主攻用户锁定"发布责任人"（只有他有"卡住"权力）
4. 红线新增："不审结论对错，只审能不能被判对错"

**下一步**：项目骨架搭建

---

### 2026-10-29 下午 （3h）

**内容**：搭建项目骨架 + 跑通冒烟测试。严格按 PRD 冻结的结构。

**产出**：

```text
src/assurance_ledger/
  core/         → 9 个 pydantic 模型（types/claim/evidence/check/ars/cost/ledger_entry/rule/event）
  schemas/      → C1-C6 六个接口契约校验器 + 启动自检
  rail/         → RailCollector / CostCalculator / EventCache（A 管）
  engine/       → RuleCompiler / ARSEngine / PlanGenerator（B 管）
  ledger/       → EvidencePacker / Checker(只做2个) / Ledger+verify / DebtTracker（C 管）
ui/package.json → Vue 3 + uPlot + axios
pyproject.toml →（当时在 docs/ 且 build-backend 写错；10-30 已移入根目录并修复）
requirements.txt → pydantic 必需 / semgrep 可选(CLI subprocess) / Vue+uPlot 前端
scripts/generate_sbom.py → CycloneDX SBOM 生成
docs/design/design_cheatsheet.md → 一页速查
```

**冒烟测试结果**（全部通过）：

- Claim locator 三级精确性判断 ✅
- RuleCompiler 正确识别"合理地比较 PE 倍数"为 SUBJECTIVE_RULE ✅
- CostCalculator: 500+300 tokens/1000 + 1200ms/1000 = 2.0 CU ✅
- ARSEngine 三段分离合成: total=22, band=D, d_score=22(先出), r_score=0 ✅
- PlanGenerator 贪心排序: add_locator(4.5 CU, eff=2.13) > add_field(9 CU, 0.67) > split_rule(8 CU, 0.62) ✅
- Ledger.verify() 哈希链校验 ✅

**依赖锁定**（严格对齐 PRD §9）：

| 依赖 | 许可证 | 引入方式 |
| --- | --- | --- |
| pydantic ≥2.6 | MIT | 必需，核心模型基类 |
| semgrep ≥1.80 | LGPL-2.1 | 可选，**CLI 子进程**（避开 LGPL 链接要求） |
| Vue 3.4 + uPlot 1.6 | MIT | 前端框架 |

**明确不引入**：Langfuse / Phoenix / OPA / Sigstore / LangGraph / DuckDB

**下一步**：W0 Rail spike（对接 openJiuwen Rail，验证 tokens/latency/claim_id 三字段能拿）

---

## 时间线（按官网/FAQ 附表，2026-10-30 修正）

|阶段|日期|产出|状态|
|---|---|---|---|
|PRD 冻结|10-29|三份 PRD 修正版|✅|
|骨架搭建|10-29|src/ui/scripts/docs/ 目录（代码多为占位）|✅|
|口径冻结 v1.2|10-30|三份 PRD 数字链/归因链/状态链打通|✅|
|准备期 6 人日|11-10 → 11-24|阈值/效度样本/DEMO Skill 定稿 + Studio 最小接入|○|
|Rail spike|11-25 → 11-30|真实 Rail 事件流采集|○|
|DEMO 开发 37 人日|11-25 → 12-27 24:00|Studio 一屏 + 47→79 完整跑通 + 30 测试 + `make demo`|○|
|创意 PPT|≤11-10|7 页；10-30 为应急早期口径|○|
|提交|12-27 24:00|最终包 + SBOM|○|
|DEMO 评审|12-28|社区专家线上评审|○|

---

### 2026-10-30 上午 （2h）

**内容**：按《调整方案_目标与功能》把口径修正与抗博弈同步进三份 PRD，并统一人日。

**产出**：

- `prd/PRD_审计就绪度ARS_v1.0_2026-10-29.md` → v1.1：§4.2 五维定义重写、§4.3 新增 PARTIAL、§4.5 三条红线、§15 变更记录（ARS-9 抗博弈、ARS-10 口径版本）
- `prd/PRD_可信可审计链路_v1.0_2026-10-29.md` → v1.1：§8 指标 +3、§9 人日 13→18、§12 变更记录（LocatorResolver、真 recompute、契约 C7、迁移清单）
- `prd/PRD_主_保证账本v2.0_2026-10-29.md` → v2.1：目标 +G7/G8、功能 +ARS-9/10 +CH-11/12/13、指标 +M13–M16、人日 31→43、附录 E 变更记录
- `应用实例清单_2026-10-30.md`：新增"质检口径 v1.1 补充"（Q1 回源解析率、Q2 PARTIAL、Q3 红队）

**关键修正**：

1. L 只认回源解析成功，不认声明精确
2. R 只认独立 verifier 复算，不认"有证据"
3. D 去硬编码、F 改 claim 级、样本不足出 PARTIAL
4. 新增契约 C7：L/R 的分子来源被钉死

**下一步**：按迁移清单改代码（checker / ars_engine / 新增 resolver），再补 Studio 一屏与测试。

---

### 2026-10-30 下午 （3h）

**内容**：按《整改计划 v1.2》打通三条链——数字链（计数→比例→总分）、归因链（每一分钱对哪一维/哪条 claim）、状态链（两层 3+3 与优先级）。三份 PRD 同步 v2.2 / v1.2。

**产出**：

- `docs/prd/PRD_主_保证账本-v2.2.md` → v2.2：设计态只算 C；`n_claims/n_rules/n_checks = 20/10/14`；47→79；34 CU、0.95 分/CU；W0/W4/W5 与附录 E.2
- `docs/prd/PRD_审计就绪度ARS-v1.2.md` → v1.2：§8 动作库（`rewrite_rule` 原地改写）、§9 报告规格、§11 20 人日、§14 计算示例 47→79、§15.2 抗博弈改绝对条数、§15.6 变更表
- `docs/prd/PRD_可信可审计链路-v1.2.md` → v1.2：去 PDF、C1–C7 进主表、S1 新增 4 check + 12 fixture、S4 双跑一致供 D
- `docs/design/应用实例清单_2026-10-30.md`：U1/U6 改 20 条 / 47→79，设计闸改设计预警，U7 分数改 54
- 旧稿（docs/ 下 5 份）已移入 `docs/archive/`；三份现役 PRD 已按要求重命名

**必须记下的更正（此前条目有不实陈述）**：

1. "`pyproject.toml` 可 pip install -e ."——根目录**没有** `pyproject.toml`，只有 `docs/pyproject.toml` 且 build-backend 写错，当前不可安装；
2. "冒烟测试全部通过"——`tests/` 为空目录，无测试文件；上面的冒烟结果来自临时脚本，未入库；
3. "UI 已搭"——`ui/` 只有 `package.json`，`ui/src`、`ui/public` 为空；
4. 历史时间线里的 W1 ~11-5、提交 ~11-15 作废，以官网 11-10 / 11-25 / 12-27 为准。

**下一步**：① 按 `docs/plan/整改计划_v2.2_2026-10-30.md` §6 做 2–3 天口径增量（删 `is_deterministic=True`、F 改 claim 级、加 PARTIAL/DESIGN_ONLY、接 resolver 入口）；② 补 `Makefile` 的 `demo` / `curve`，让 `demo_numbers.py` 读 `fixtures/demo_case.json`；③ 把 47→79 的计数固化为 `fixtures/demo_case.json` 并加测试。

---

### 2026-11-04 C 端 R1 （按《C 端技术方案 v1.0》）

**内容**：打通 S1 装配、S4 判定、S5 账本、S6 决策、S7 治理，用 A 的 100 条真实证据跑通 replay、主 checker、独立 verifier、账本、闸门和只读 API，冻结 D 端消费的 JSON 契约。

**产出**：

- C 模块：`ledger/evaluator.py`、`checker.py`、`verifier.py`、`replay.py`、`ledger.py`、`debt_tracker.py`、`observation.py`、`contracts_c7.py`、`report.py`、`claim_map.py`、`canonical.py`、`integrity.py`、`pipeline.py`
- 脚本：`scripts/assurance.py`（run/replay/check/verify-ledger/gate/export/serve，退出码 0/2/3/4/5）、`serve_api.py`、`verify_ledger.py`
- 映射：`fixtures/a_100/claim-map-v1.json`，100 条，`<` 48 / `>` 46 / `==` 6，与方案 §4.1 一致
- 契约：`docs/api/API_CONTRACT-v1.md`、`docs/api/schemas/`（5 个 draft 2020-12 schema）、`docs/api/examples/`
- 测试：C 新增 11 个测试文件、108 项（107 通过 + 1 待 D 端源码）；B 的 240 条全过
- 100 条端到端：verified 100 / refuted 0 / indeterminate 0；ARS COMPLETE 100 分 A 档；闸门 release；账本 102 条 PASS；M6 100/100；M13 20/20
- SBOM：`sbom.json`（CycloneDX 1.6，11 个组件）；`Makefile` 补齐 install/test/mypy/sbom/run/verify/api/curve

**阻塞 / 边界**：

- A 的 `fixtures/a_acceptance` 中 2 failed + 14 error 全部因 `openjiuwen` 需要 Python < 3.14，本机 3.14 无法安装；其余 A 测试 133 项通过
- `ledger/resolver.py` 与 `ledger/packer.py` 的 mypy 告警属 A 文件，未改；C 模块 mypy 干净
- core v0.2 与 C7 补丁待接口负责人批准；`schemas/contracts.py` 未改
- 不宣称 M9 全链路达标；哈希链无签名/锚点，链尾截断不可检测
- 47→79 只属于 B 的 20 条合成基准，与 100 条真实证据不共用分母

**下一步**：B 用 C 的 `signals.json` 重算 ARS 与 PARTIAL 状态；A 用 C replay 重做最小集删除测试（CH-M4）；D 按 `API_CONTRACT-v1` 接三接口。

---

### 2026-11-05 C 端 R2（接 A 的 CH-L / CH-M4 与 B 的规则定版）

**内容**：接入 A 的读回值匹配、支持 A 的 `assurance-rule-binding-v1` 封装、把 C 的临时规则模板迁移到 B 的正式规则 ID，并并入 B 的 R2 交付文件。

**产出**：

- CH-L：`evaluator.resolve_all` 先做 C 的结构/公司/字段/主位置检查，再调用 A 的 `resolver.resolve_bytes` 核对读回值；只有两步都过才计 L 成功
- CH-M4：`rule_from_payload` 和独立 `verifier` 识别 `assurance-rule-binding-v1`，只取已编译的 `b-cmp-v1` IR；最小证据为 source-snapshot、claim-inputs、rule
- 映射：新增 `fixtures/a_100/claim-map-v2.json`，rule_id 改为 `b-pe-*-industry@1`，保留 `legacy_rule_id` 和 `migrated_from.digest`；v1 只读兼容，不静默改写
- 规则对齐：`tests/test_c_b_alignment.py` 验证 9 条 fixture、六算子、字段/常量、非数值/非有限值
- B 文件：按文件并入 `fixtures/b_rules/`、`scripts/b_recompute.py`、4 个 B 测试和 2 份 B 交接文档；`b_recompute.py` 只加一行 v2 格式兼容
- 成本：`measurements.json` 增加 replay 和 verifier 两项，400 条全部 measured、unknown = 0
- 删除测试：`scripts/deletion_test.py` 代 A 跑 CH-M4，100 个 full 包 + 1 个 binding 包全过；B 的 v1/v2 映射各自复算均 PASS 且计数一致
- 文档：`docs/handoff/C_R2_接入回传_2026-11-05.md`

**验证**：`tests/` 429 passed 1 skipped；全仓 604 passed 1 skipped；B 的 R2 测试 34 passed；100 条端到端 verified 100，ARS 100 分 A 档，L/R/D/F 全满，M6 100/100，M13 20/20，闸门 release，账本 102 条 PASS；B 用 v1/v2 映射各自复算均 `PASS`；CH-M4 删除测试 100/100 + binding 1/1

**阻塞 / 边界**：

- A 的 `fixtures/a_acceptance` 仍 2 failed + 14 error，全部因本机 Python 3.14 无法安装 `openjiuwen`，需在 3.10–3.13 复跑
- `core/` v0.2 与 C7 补丁仍待接口负责人批准；`schemas/contracts.py` 未改
- 独立 verifier 用 `Fraction` 精确比较，与 A 的 `1e-6` 相对容差是两套口径，边界数值不宣称等价
- CH-M4 正式删除测试结论仍等 A 重跑；哈希链仍无签名/锚点

**下一步**：A 用本回传版本复跑 CH-M4 并签收（C 已代跑 100/100）；B 确认 v1/v2 复算结果（C 已跑均 PASS）；接口负责人审批 core v0.2 与 C7；D 继续按 `API_CONTRACT-v1` 接三接口

---

### 2026-11-11 B v2.7 首轮计算层迁移（约 1.5h）

**内容**：基于 `main@7c6bc88` 新增 v2.7 事实端口、三类标记及依赖传播、追加式加权债务、八项运行读数和 Skill 聚合；保留旧 ARS 接口。修复旧测试时钟依赖，未调整生产新鲜度判定。主审补齐错误证据绑定、孤儿债务、长链、部分缺证、事件恢复及父子冲突等边界。

**产出**：`engine/v27/`、`scripts/b_v27_demo.py`、`fixtures/b_v27/`、五份新版回归测试；[接口契约](api/B_V27_CONTRACT.md)、[交接说明](handoff/B_v27_R1_2026-11-11.md)。

**验证**：`tests/` 536 passed、1 skipped（其中新版 102 项）；主审独立离线核对 26 项 PASS。合成债务 6 条、权重 11，消解 3 条后剩余 3 条、权重 5，6 开立与 3 消解事件完整保留。

**边界**：当前缺少 `ui/src`；SDK 采集环境缺少 `openjiuwen` / `openai`；未做真实 Gate 性能、100 次 shadow、完整钩子覆盖或签名账本验收。变更仅保留本地 `B-v27-20261111`，未提交或推送。

**下一步**：A/C 按新版事实端口提供真实输入；C 接债务事件持久化、独立回放事实和运行结束结算；D 接八项读数与样本提示，再做跨模块联调。

---

### 2026-11-11 B v2.7 提交交付准备

**内容**：整理首轮 v2.7 计算层实现、回归测试、接口契约及交接说明，21 个文件已暂存；准备了写明完成范围、本地验证证据与 A/C/D 待联调边界的 PR 正文，目标分支为 `main`。

**产出**：提交与 PR 以 Git 记录为准；[接口契约](api/B_V27_CONTRACT.md)、[交接说明](handoff/B_v27_R1_2026-11-11.md)。

**验证**：提交前确认源码哈希与上轮验证记录一致：`tests/` 536 passed、1 skipped；新版 102 项；补充独立核对 26 项 PASS。仅交付文档状态有更新，计算代码未再调整。

**认证与署名**：准备阶段缺少 Git 作者及 GitHub 登录；现已由用户完成登录，确认使用 `dingdingdinglei` 账号及其 GitHub noreply 邮箱署名。提交与 PR 发布状态以 Git / PR 记录为准。

**下一步**：完成提交、推送和 PR；A/C/D 按交接边界联调。本次交付不构成 SDK 采集、真实 Gate、shadow 误报或签名账本验收。

---

### 2026-11-18 C v2.7 运行文件评测首轮

**内容**：按新版分工接续 C，复用上一轮 B 的 `engine/v27`，新增运行信息、连续事件流与证据内容的文件适配器。检查引用归属及 RFC8785 内容哈希，输出三类标记、债务开立/消解历史与八项运行读数，支持预期值核对和债务历史续算。缺内容或哈希的证据不会凭摘要时间获得时效成功。B 计算代码及旧测试未改。

**产出**：`scripts/c_v27_evaluate.py`、`evaluation/v27.py`、合成 `fixtures/c_v27/`、28 项适配层测试、[C 评测说明](handoff/C_V27_EVALUATOR.md)。当前工作分支为 `C-v27-evaluator-20261118`，基于 `3fd4504`。

**验证**：`tests/` **564 passed、1 skipped、2 warnings**；样例 41 项预期一致；主审将上一轮 B 的 11→5 债务故事转换后核对 13 项比率/债务值并验证幂等恢复。旧 API 在受限沙箱内阻塞于 Windows socketpair，在允许本机回环通信后通过全量回归；未修改 API 或测试断言。

**边界与下一步**：当前为本地文件评测契约，回放及重新过闸结果消费输入事实，内容哈希不认证来源或身份。需与新版 A 对接事件导出、SQLite、恢复及独立校验，与 B 对接真实 Gate/受控工具事实，与 D 对接 API 与界面；本轮不构成上述链路的验收。

---

### 2026-11-25 C v2.7 评测脚本 PR 交付复核

**交付**：使用已认证的 `dingdingdinglei` 账号，将本轮 11 文件提交更新到 `origin/main@f78eb3c`，保留主分支其他成员的 UI、SDK 与审批实现。交付分支为 `C-v27-evaluator-20261118`，提交与 PR 状态以 Git / PR 记录为准。

**复核**：当前基线相关测试 **130 passed**（B v2.7 102 项 + C 新增 28 项）；合成样例 41 项预期一致；上一轮 B 样例 13 项读数/债务及幂等续算通过；`git diff --check` 通过。11 月 18 日全量 564/1/2 为历史快照记录，未宣称今天重跑最新主分支全量测试。

**边界**：本轮交付本地文件适配与离线评测；真实事件导出、SQLite、独立回放、Gate 事实以及 API/UI 消费该报告仍需联调。详见 [C 评测说明](handoff/C_V27_EVALUATOR.md)。

---

### 2026-11-25（C，约 1h）

**内容**：复核最新 main 与 C 的 PR #12，补齐 A M1 账本评测适配、版本快照/对比、显式规则发布评估及债务报价；恢复 UI 命令边界测试，新增 Python core/SDK 三轮 CI。

**产出**：[C 交接与联调边界](handoff/C_V27_M1_AND_BASELINE.md)、[本机基线证据](handoff/C_V27_BASELINE_EVIDENCE.json)。本机冻结 822 项，三轮均 821 passed / 1 登记 skip / 0 failed / 0 errors；A 写入器到 C 的独立核对 18 项通过。

**阻塞**：本机缺 openjiuwen，SDK 预检 BLOCKED；本机 3.14 不等于 A 的锁环境。正式 Gate 回放、typed debt 消解映射及 D 真实授权/API 接线仍需联调。

**下一步**：以 PR 检查验收 3.12 两个锁环境，按交接说明连接 A/B/D 的真实生产者和服务；不把纯计算/合成结果记作产品全链路验收。

---

### 2026-11-26 后端 FastAPI 平台 M1/M4 基础（backend 分支）

**内容**：按 `draft/开发文档/TemisGuard-v2.7_FastAPI平台开发方案_2026-11-26.md` 在 `backend` 分支建立中央服务：配置、SQLite 前向迁移、单写者队列、Argon2id 本地账号、服务端会话/CSRF、五角色 RBAC、worker 注册/心跳/turn claim、意图先落账、四值 Gate、审批原子消费、SSE 重放、运行生命周期、八项读数/债务/回放/报价/发布评估、授权 JSONL 导出及公共接口文档生成。旧 `ledger.json` 与只读 `/api/*` 兼容接口保留，`ui/` 未改动。

**产出**：`src/assurance_ledger/{api,auth,workers,policy,gate,runs,readings}/`、`ledger/{writer,migrations,chain,export}.py`、`configs/platform.example.toml`、`scripts/{run_platform,create_admin,migrate_db,backup_db,publish_policy,export_openapi}.py`、`docs/api/generated/`、`tests/platform/`。

**验证**：`tests/platform` 36 项通过（会话/CSRF/限流、运行幂等与分页、SSE+审批、审批过期/参数指纹/重复消费、DENY/UNHOOKED/REWRITE、受控文件/命令/Git 工具、worker 内部协议+guarded_call、债务快照与消解历史、管理/报价、导出独立哈希校验、文档一致性）；连续多轮无失败。本机实测（Windows 11 / Python 3.14 / 单写者）：持久化 P95 1.374ms，Gate P95 0.4654ms。全量测试 1033 passed / 3 failed / 14 errors，失败与错误均为既有基线（缺 openjiuwen、pytest 9 nodeid 差异），未新增失败。

**边界**：PRD 锁定的 `openjiuwen==0.1.20.post1` 当前不在 PyPI 公共索引（可检索最新为 `0.1.13.post1`），仓库也无对应 wheel；三框架真实 SDK 执行前阻断适配因此尚未实现，worker 内部协议与适配器入口已就绪，适配器缺失时显式退出、不注册虚假能力。`types.ts` 未生成；报价费率为合成示例，不代表生产计价。公共 API 文档只覆盖 `/api/v27` 与兼容接口，`/internal/v1/*` 不提供给前端。详见 [后端状态与联调边界](handoff/BACKEND_v27_STATUS.md)。

**下一步**：为 openJiuwen/LangGraph/Agents 锁定版本并实现真实 guarded_call；补 11 类决策覆盖与三框架场景矩阵；接真实命令/文件/Git 受控工具；完成 M5 八项评测与 shadow/红队证据。

---

### 2026-11-26 Docker 部署验证

**内容**：新增多阶段 `Dockerfile`（Node 构建现有 `ui/`、Nginx 非特权静态入口、Python 3.12 中央服务）、`docker-compose.yml`、Nginx 同源代理、容器入口脚本、非交互管理员初始化与演示 seed 脚本。`app` 以 UID 10001 非 root 运行，数据/输出/工作目录使用命名卷；`/internal/` 在 Nginx 层显式 404。

**产出**：`Dockerfile`、`docker-compose.yml`、`.dockerignore`、`.env.example`、`deploy/nginx.conf`、`configs/platform.docker.toml`、`scripts/docker_entrypoint.sh`、`scripts/seed_demo.py`、[Docker 部署说明](deploy/DOCKER.md)。

**验证**：`docker compose build` 成功；`docker compose up -d` 后 app/web 均 healthy；8080 登录、运行列表、审计、债务、评估通过；Nginx `/healthz` 200、`/internal/` 404；容器内 `id` 为 `uid=10001(temis)`。演示数据由 `scripts/seed_demo.py` 写入，属合成样例，不计三框架或产品验收。

**边界**：三框架真实适配未完成，镜像默认不启动 worker，`/readyz` 在无 worker 时为 503；独立容器 worker 的回环鉴权仍需单独设计。镜像构建与本地 Compose 验证已完成，未推送镜像仓库。

---

### 2026-11-26 后端完成度复评（backend@804904a）

**内容**：拉取 main 最新提交（PR #14 三框架文件审批），按开发文档 M0–M6 退出条件重评；确认 9 次在线文件审批通过，同时明确生产适配器仍只覆盖 `write_file`，M5 硬门禁尚无证据。

**产出**：[后端完成度审计与后续计划](../draft/TemisGuard-v2.7_后端完成度审计与后续计划_2026-11-26.md)；`tests/platform` 41 passed，全量 1039 passed / 2 failed / 14 errors（均为 `fixtures/a_acceptance` 既有基线）。

**阻塞**：M2 缺 REWRITE、异常、取消、并发、恢复、委派与其余决策类；M5 的 shadow、红队、11 类覆盖、3 轮 + 2 次 resume 无记录。

**下一步**：按计划批次 1 同步过时文档与锁文件，批次 2 把 M0 探针 S01–S12 折入生产适配器，批次 3 执行 M5 门禁取样。

---

### 2026-11-27 后端完善批次 1（backend 分支）

**内容**：按[后端完成度审计与后续计划](../draft/TemisGuard-v2.7_后端完成度审计与后续计划_2026-11-26.md)完成批次 1：文档状态同步、框架锁文件、SQLite 独立校验入口、启动门控与只读降级、断言/恢复/示例测试。批次 2 在协议层推进：运行级父子委派、11 类决策覆盖报告、场景矩阵。

**产出**：`verify_ledger.py --database`、`verify_decision_coverage.py`、`server.startup_wait_seconds`、`POST /runs/create.parent_run_id`、`requirements/m2-frameworks-py312.lock.txt`、`tests/platform` 新增 8 个测试文件、`tests/contracts/index.json`；同步 `CHANGELOG`、`BACKEND_v27_STATUS`、15 份前端契约状态行与 `B_DEMO_WORKERS`。

**验证**：`tests/platform tests/contracts` 197 passed；全量 1068 passed / 3 failed / 14 errors，失败与错误均为既有基线（`fixtures/a_acceptance` 与 pytest 9 nodeid 差异）。`verify_ledger` 负例覆盖中间篡改、尾部截断、空库、缺库；示例脚本在真实 uvicorn 上跑通登录→审计→回放→导出。

**边界**：三框架生产适配器仍只注册文件写入；REWRITE、异常、取消、并发、恢复、委派在线记录未取得，协议层测试不计三框架验收。服务端仍无取消端点。openJiuwen `0.1.20.post1` 制品获取方式未记录，干净环境不可复现。M5 硬门禁未开始。

**下一步**：批次 2 把删除/命令/网络/Git/委派工具接入三个生产适配器并补在线矩阵；记录 openJiuwen 制品来源；批次 3 执行 shadow、红队、回放与导出独立复核。

---

### 2026-11-27 后端架构完善批次（backend 分支）

**内容**：按[后端架构完善方案](../draft/开发文档/TemisGuard-v2.7_后端架构完善方案_2026-11-27.md)推进工作流 A、C、D：导出签名检查点、取消/停机/恢复时延、内部限流与 Git/命令资源边界。

**产出**：`ledger/export_checkpoint.py`（清单签名与独立校验）、`GET /runs/{run_id}/exports/{export_id}/checkpoint`、导出响应头 `X-Export-Checkpoint-*`、`init_checkpoint_key.py`、`verify_export.py`、`backup_db.py` 默认签名、`verify_ledger.py --checkpoint`、`docs/deploy/BACKUP.md`；`POST /runs/{run_id}/cancel`、`GET /internal/v1/turns/{id}/control`、`turn_cancel_requested` 与 `turn_failed.outcome=cancelled`、停机收尾与 503 写保护；`api/limits.py`（1 MiB body、令牌桶、超时）、Gate Git 允许清单与命令 rlimit；迁移 v3（`exports.checkpoint_sha256`、`snapshots.storage`、取消状态）。

**验证**：`tests/platform tests/contracts` 225 passed / 1 skipped；全量 1096 passed / 3 failed / 14 errors，失败与错误均为既有基线（缺 `openjiuwen` 与 pytest nodeid 差异）。新增测试覆盖检查点篡改/截断、无密钥显式不可用、越权、413/429、Git 允许清单、命令超时与 POSIX 资源限制、四类取消路径、停机标记与 55 秒恢复边界。

**边界**：检查点只证明导出字节与签名时刻一致，私钥保管与离线留存由运维负责；Windows Job Object 不可用时标记 `command_limits=partial`，不宣称完整资源隔离。取消只保证“最多一次副作用”，未知结果进复核队列不重试。

**下一步**：批次 2 可观测性（JSON 日志、指标、OTel）与投影重建/大快照落盘；批次 3 多工具适配器与三框架在线矩阵；随后 M5 验收运行器。

### 2026-11-27 可观测性与快照落盘（backend 分支）

**内容**：完成工作流 B（JSON 日志、Prometheus 指标、可选 OTel）与工作流 E.2（大快照落盘）。

**产出**：`observability/{logging,metrics,otel}.py`、`GET /metrics`、九项指标与调用点埋点、`SnapshotStore(storage=inline|file)` 与相对路径落盘、导出/回放/决策日志统一按存储根读取；新增 `test_observability.py`、`test_snapshot_storage.py`。

**验证**：`tests/platform tests/contracts` 235 passed / 1 skipped；指标标签只取有限枚举，OTel 关闭时导出字节不变；大快照缺失或摘要不符报错而非回退空值。

**边界**：工作流 E.1 投影重建 CLI 未实现（`turns` 的 `request_id`/`request_hash` 无法只从事件还原，需要专门设计重放口径）；`worker_restarts_total` 仅在 supervisor 进程退出重启时累加。

**下一步**：设计投影重建的重放口径后补 `scripts/rebuild_projections.py`；进入批次 3 多工具适配器与三框架在线矩阵。

---

### 2026-11-28 C 平台联调与口径修复

**内容**：修正规则 MATCH 冒充事实复算与默认发布阈值；新发布评估不采信旧成功位/unknown 元数据。新增平台库/JSONL 离线评测，导出可选版本化事实上下文并纳入全字节签名；A/C 共用内容寻址路径保护，原 M1 CLI 增加自定义快照根目录与输入别名保护。

**产出**：[联调与 A 配合边界](handoff/C_PLATFORM_PARITY_2026-11-28.md)、[实测证据](handoff/C_PLATFORM_PARITY_EVIDENCE_2026-11-28.json)，新增 58 项用例。

**验证**：冻结核心 990 项，连续三轮均 987 passed / 3 登记 skipped / 0 failed / 0 errors；源码、用例和依赖一致。pip check、既有导出/签名兼容、公共契约生成一致性通过；本机 Python 3.14 结果与严格 3.12 CI 分开记录。

**边界与下一步**：A 需确认导出可选字段契约、旧导出重导出、冻结历史的审计式修订、事件/投影重建来源和存储/密钥运维。C/D 孤儿分母展示契约仍需接线；本轮不计真实模型/三框架/M5 验收。

### 2026-11-29 B 三框架受控文件删除

在 `65be445` 上为 openJiuwen、LangGraph 和 OpenAI Agents SDK 接入 `delete_file`。三个 worker 在同一决策上核对模型选择、SDK 回调和发给中央审批的参数。原写入命令和公开 API 继续适用。

三批真实联调覆盖 9 个不同组合。3 次批准实际删除文件，6 次拒绝或超时均保留原文件。9 次重新订阅事件均通过账本和文件复核。另用固定模型响应验证三个框架原有的写入和纯对话路径，共 6 项通过。Python 3.12 全仓回归 1190 项通过、3 项因平台条件跳过。首批有一次领取前失败，已保留记录及供 A 核对的独立复现步骤。[复验说明](handoff/B_DEMO_WORKERS.md) · [逐次证据](reviews/baseline/b-delete-workers-20261129.json)

### 2026-11-29 B 三框架 M2 执行控制

三个正式 worker 接入版本诊断、向部署人登记的地址发通知，以及向登记分支普通推送。Git 意图绑定源提交和目标，策略仅删除规则指定的参数并重新判定。运行中取消使用中央控制接口；通知或远端发布回执不确定时转为结果未知，worker 只可重传同一次执行的记账回执。

DeepSeek 分批复验通过 21 个不同组合。每个框架均通过直接阻断、命令放行、Git 参数改写、审批后失败、批准通知和等待时取消，以及一次三段两续跑。另用固定响应验证每个 SDK 中 10 个真实并发回调的身份隔离。纯规则顺序测量 2,000 次写文件判定，P95 为 0.7887 ms。Python 3.12 全仓回归 1202 passed，3 skipped，14 warnings。36 个公共端点对应的四份生成契约与仓库逐字节一致。[复验命令与部署配置](handoff/B_DEMO_WORKERS.md) · [按框架的结果及失败批次](reviews/baseline/b-m2-workspace-controls-20261129.json)

接续依赖包括中央服务领取前失联判定、worker 创建子运行的受权接口、团队指定的 HTTPS 测试远端，以及 B/C 的真实 shadow 采集与人工标注。本次程序化审批样本仅用于 M2。

### 2026-11-29 B 弃用警告与 SDK 对照复验

债务、决策和豁免记录使用显式 UTC 生成时间，沿用历史 JSON 时间格式。新增三项回归用例。按 v2.7 部署时继续安装官方 openJiuwen `0.1.20.post1`。它在全仓测试中触发 13 条弃用提醒，来自两处配置类、三个 ORM 装饰器和八次枚举字段生成。

同一批 1,208 个测试在 Ubuntu 全部通过。Windows 通过 1,205 项，两项符号链接和一项 POSIX 内存限制由 Ubuntu 实测覆盖。单独构建的 SDK 补丁版 `0.1.20.post1+temis.1` 在两个系统的全部可执行测试中均通过“警告即错误”检查。是否启用补丁由团队决定；按 PRD 第 10.2 节完成正式评测后再更新发布基线。[补丁与复验步骤](../requirements/patches/openjiuwen-0.1.20.post1/README.md) · [双平台对照结果](reviews/baseline/b-sdk-warnings-20261129.json)

### 2026-11-30 B 三框架演示原始证据

用官方 openJiuwen、LangGraph 和 OpenAI Agents SDK 接入 DeepSeek，覆盖写入与删除的三种审批结果，以及七种执行控制场景。39 个不同组合均取得可离线核验的记录，共 45 个决策、237 条账本事件。首批 3 次 Git 请求在工具意图前结束，原始批次保留失败，新实例 3 次复跑通过。

B 的验证脚本可以从现有授权接口带回原始事件和签名检查点。解压后可按运行和决策编号核对批准、拒绝、参数改写与续跑。Windows 官方依赖全仓 1,215 项通过、3 项平台跳过、13 条 SDK 弃用提醒。下一步等待 worker 子运行接口和团队授权的外部测试目标，M5 真实使用样本与人工标注由 B/C 协作。[复核步骤](handoff/B_DEMO_WORKERS.md) · [证据包](reviews/baseline/b-demo-signed-20261130.zip)

### 2026-12-02 B 工作台发布审批复核

**内容**：在 `main@2527e1d` 上通过实际网页连接官方 openJiuwen worker 与 DeepSeek，复核开发者/评审账号权限、一次批准写入与一次拒绝不写文件；两次自动化调试错过审批窗口，平台按系统超时记录，执行次数为零。同一实例连续 30 分 15 秒、122 次就绪采样正常；重启后两次签名导出逐条比较，仅 `exported_at` 不同。

**产出**：[工作台演示证据包](reviews/baseline/b-release-workbench-20261202.zip)、[发布说明案例](../examples/openjiuwen-release-note/README.md)、`scripts/b_release_workbench.py`、`scripts/verify_b_release_note.py`、`tests/platform/test_b_release_note.py`。

**阻塞**：正式父子委派等待 worker 端可调用、绑定父决策且可防重复创建的子运行接口；真实外部 HTTPS Git 远端仍待团队提供。

**下一步**：补齐 worker 原生委派接口与三框架在线委派记录；M5 使用另行采集的真实任务与人工标注。

### 2026-12-03 未领取 turn 修复与 worker 原生委派

**内容**：修复恢复扫描把未领取的 `starting` turn 立即判为 `unknown` 的缺陷，改按 `created_at` 与 55 秒领取阈值判断。新增内部端点 `POST /internal/v1/runs/child`，worker 依据已放行的 `delegate` 决策创建子运行；父子决策与 worker 绑定，同一父决策默认只建一个子运行，`(parent_run_id, parent_decision_id, request_id)` 幂等。新增迁移 v4 `delegations` 表。三个生产适配器注册 `delegate_task`，委派结果写入父决策证据。

**产出**：`runs/execution.py` 恢复逻辑、`runs/lifecycle.py` 子运行创建、`api/routers/internal.py` 内部端点、`adapters/workspace_tools.py` 与 `adapters/file_turn.py` 委派接线、`tests/platform/test_delegation_contract.py` 与 `test_recovery_contract.py` 回归用例、`docs/api/generated/openapi-v27.json`。

**验证**：`python -m pytest -q tests/platform` 197 passed、1 skipped；新增 8 个委派用例与 1 个领取宽限用例。

**阻塞**：三框架在线委派记录需按 M2 矩阵补采；投影重建 CLI 与 M5 人工标注不在本批。

**下一步**：补三框架在线委派复验、投影重建口径与 M5 硬门禁证据。

### 2026-12-07 主线同步与跨轮上下文接入

**内容**：合并 `origin/main@d3791e9`（模型前隐私检查、原生委派、领取恢复、模型请求前任务文本检查），解决迁移、恢复扫描与工作台样式三处冲突；未领取轮次维持“已知失败”语义，不虚增复核队列。为 Agent 对话接入历史上下文：已完成轮次的用户原文与助手正文（附本轮工具名）在发轮次时写入上下文快照，随领取下发；失败或未知轮次不进入上下文；窗口 20 条消息、8000 字符，按最近轮次截断；历史与当前任务共用发送前隐私检查。

**产出**：schema v5（`agent_conversation_contexts`，只可追加；兼容已执行旧 v4 的本地库）；`TurnRequest.history`、服务端装配与窗口截断、worker 载荷校验、`deepseek_step` 历史消息与隐私拦截；对话页文案更新；性能矩阵扩为八页 × 四档。

**验证**：`tests/platform tests/contracts` 360 passed / 1 skipped；全量 1266 passed，2 failed + 14 errors 均为当前环境缺 `openjiuwen`，在 SDK 环境 `fixtures/a_acceptance` 128 passed；前端 `npm run verify` 退出 0（类型、Lint、样式、契约、172 单测、生产构建、体积预算、128 浏览器用例、八页四档性能）。A 的 Python 3.12 锁定冻结三轮 PASS：1092 个固定 nodeid，每轮 1089 通过、3 登记跳过、0 失败，源码与依赖指纹一致（`outputs/a-review-20261207-r2/summary.json`）。首次冻结第三轮出现 1 个 setup 级 `PermissionError`（临时目录），单测复跑通过，失败报告保留在 `outputs/a-review-20261207`，不将重跑结果写成首轮即通过。A 的进程级恢复探针在 worker 退出后 59.922 秒落定 UNKNOWN_OUTCOME（`outputs/a-recovery-20261207/probe.log`）；B 的本机规则测量 Gate P95 0.4285ms、意图落账 P95 14.333ms、结果落账 P95 11.243ms（`outputs/b-bench-20261207/bench.json`）。

**边界**：本轮未推送、未开 PR；跨轮在线模型验收、网络远端 Git、Narrator 实际读屏仍未关闭；C2 的 typed debt 无损映射与孤儿断言分母仍阻塞。

**下一步**：推送并按最新 main 重建 PR；在授权范围内跑三框架跨轮追问与工具追问；补 C2 契约后关闭评测缺口。

### 2026-12-07 C2 孤儿断言分母保真（D 侧）

**内容**：`compute_run` 增加 `decision_scope_count`，显式表达“真实决策 + 无归属断言”的读数分母；不把孤儿伪造成决策 ID。评估 API 不再因孤儿断言静默丢弃整次运行，管理快照投影与前端 `sample_runs` 契约改为用范围计数核对证据类分母，并在样本列表标注“含无归属断言”。C2 的 A 侧 typed debt 无损映射仍需 A 提供映射事实。

**产出**：`engine/v27/readings.py`、`readings/service.py`、`evaluation/management.py`、`ui/src/components/workbench/evaluations.ts`、`EvaluationPanel.vue`、`docs/api/v27-evaluation-frontend-contract.md`；B/C/平台/前端各层对应测试。

**验证**：`tests/platform tests/contracts` 360 passed / 1 skipped；B/C 根模块 226 passed；`tests` 全量 1089 passed / 3 skipped。冻结三轮 1092 个固定 nodeid 每轮 1089 通过、3 登记跳过、0 失败，身份与源码指纹一致（当前源码指纹见 `outputs/a-review-20261208-r7/summary.json`；C2 改动后的首轮通过记录为 `outputs/a-review-20261207-r3b/summary.json`）。前端 typecheck、ESLint、Stylelint、契约校验、173 单测、生产构建、体积预算、128 浏览器用例、八页四档性能全部通过。首轮冻结在未设置 `PYTHONPATH=src` 时子进程缺 `assurance_ledger`，1 项环境失败；失败报告保留在 `outputs/a-review-20261207-r3`，未将修正后的重跑写成首轮即通过。

**边界**：未推送；未把本项写成三类标记与快照回放的 M5 验收；C2 的 A 侧 typed debt 无损映射仍待 A 提供映射事实。

### 2026-12-07 D3 本地生命周期与备份恢复

**内容**：新增 `scripts/verify_platform_lifecycle.py`，用独立临时配置与回环端口完成三轮“启动 → `/healthz` → `/readyz` 检查 → 优雅停止”，再做一次备份、复制恢复与完整性/版本/表行数校验。探测不启动框架 worker、不联网、不调用模型。

**证据**：`outputs/d3-lifecycle-20261207-r3/summary.json` 三轮均 healthy，启动 1.156–1.218 s，优雅停止 0.14–0.204 s，日志含 `Application shutdown complete` 且端口释放；备份/恢复 `integrity_check=ok`、`schema_version=5`、29 张表行数一致、两侧 SHA-256 相同。未启动 worker 时 `/readyz` 为 503，但 `database_writable` 与 `schema_current` 为 true，已在脚本中单独核对。

**边界**：撰写本节时本机 Docker 守护进程未运行；Docker 恢复后的镜像级证据见下节。未推送。

### 2026-12-07 D3 容器镜像与干净环境（Docker 恢复后）

**内容**：用 Git 跟踪文件树作为构建上下文生成 `temisguard/app:v2.7` 与 `temisguard/web:v2.7`（构建上下文排除无法访问的测试临时目录）；新增 `scripts/verify_docker_lifecycle.py`，以独立 compose 项目完成三轮 `up --wait → 容器健康 → HTTP 探针 → down`，并在停止后从命名卷读取 schema。宿主 8080 被其他项目占用，演练用 `127.0.0.1:18080` 覆盖端口并同步 `TEMIS_PUBLIC_ORIGIN`。

**证据**：`outputs/d3-docker-20261207-r3/summary.json` 三轮均 PASS：up 12.91–12.99 s、down 1.89–1.98 s，app/web 均 healthy，`/healthz` 200，首页 200 且含应用标记，停止后无残留容器，数据卷 schema 5。`/readyz` 503 且 `worker_registered=false`、`database_writable/schema_current=true`，与镜像不启动框架 worker 的设计一致。干净容器证据：`outputs/d3-docker-20261207-r3/clean-env-worker.json`，`python:3.12-slim` 中安装 `.[api,ledger_crypto]` 后 worker 入口正常输出 `--framework` 用法。

**边界**：CI 失败注入已在本地按同一命令完成负向验证；托管 GitHub Actions 的红色构建仍未触发（如需线上证据需可写远端与 Actions 运行）。镜像按设计不包含三框架 SDK worker；未推送。

### 2026-12-07 D3 CI 门禁失败注入（本地）

**内容**：按 `.github/workflows/python-verify.yml` 的同一条命令 `python -m pytest tests/platform -q` 注入一个必然失败的临时测试，确认门禁返回非零；随后删除注入文件并复跑确认恢复。

**证据**：`outputs/d3-docker-20261207-r3/ci-failure-injection.json`。注入轮退出 1，`1 failed, 232 passed, 1 skipped`；清理后复跑退出 0，`232 passed, 1 skipped`；注入文件 SHA-256 与内容已记录，清理后 Git 无残留。

**边界**：这是本地门禁传播验证，不等同于托管 CI 的红色构建记录；未推送。

### 2026-12-07 D3 无密钥交付包

**内容**：新增 `scripts/build_delivery_package.py`，仅打包 Git 跟踪文件（跳过 `.env`、私钥/证书、密钥文件名），逐文件扫描私钥 PEM、OpenAI/GitHub/AWS 凭据与 Bearer 值，生成确定性 ZIP、`manifest.json` 与 `secret-scan.json`；占位符（含 `not-a-real`、`example` 等标记）单独记录，不计为真实凭据。

**证据**：`outputs/delivery-20261207-r2/` 由 `e2e189a` 构建，2092 个文件、包内 103,151,573 字节、ZIP 可读；`secret_hits=[]`，2 条已声明占位符（`fixtures/a_capture/test_model_setup.py` 与 `docs/PROGRESS.md` 中的 `sk-offline-test-not-a-real-key` 引用）；`skipped_sensitive_names=[]`。

**边界**：交付包不含未跟踪文件与 `outputs/`，不替代 Docker 镜像或干净环境安装验收；未推送。

### 2026-12-08 B1 控制矩阵修复与委派场景

**内容**：修复两处测试侧回归——固定模型 worker 的 `plan` 缺少 `history` 参数，导致三框架都无法起轮；本机 `.venv-m0-frameworks` 缺少仓库锁文件已包含的 `python-dotenv 1.2.4` 与 `rfc8785 0.1.4`，补齐后恢复。控制矩阵新增 `delegate` 场景：委派门禁 ALLOW，校验 `EXEC_FINISHED` 输出的 `child_run_id`/`parent_run_id`，并回读 `runs` 表确认父子关联已持久化；委派标题按框架唯一，避免固定计划路径冲突。

**证据**：`outputs/b1-controls-20261208-r3/report.json`，三框架 24/24（每框架 7 个控制场景 `deny/failed/allow/rewrite/notice/delegate/cancel` + `resume` 三段），147 条事件，`offline_verification=PASS`，链验证通过；另保留 `outputs/b1-delegate-j`、`outputs/b1-delegate-graph`、`outputs/b1-delegate-agents` 单场景报告。

**边界**：固定模型离线运行，非在线 DeepSeek；worker 工具面覆盖 6/11 类，`policy_decision`、`human_ack`、`abort`、`run_close`、`final_claim` 仍为平台侧语义，未纳入 worker 矩阵；本机 venv 修复属环境补齐，锁文件本身无需变更。未推送。

### 2026-12-15 ICT 3.2 仓库内整合

**内容**：把 3.2 从 `outputs/ict32-local`（被 `.gitignore` 忽略）与 `新建文件夹` 的散件整理成仓库内可运行的版本。复核引擎入 `src/assurance_ledger/recompute/`（`impact_rules.py` 197 行、`adapter.py` 131 行、`selftest.py` 158 行，`adapter` 改为包内/目录内双模式导入）；冻结清单与四份披露原件入 `fixtures/ict32/`；只读查阅页入 `ui/public/ict32/`；P1 后端与门禁的 15 个源码件入 `tests/data/ict32/` 作夹具；38 件交付包去重后归档 `docs/ICT-3.2/bundles/`（`bundles/` 列入 `.gitignore`，仓库只跟踪 `BUNDLE-INDEX.md`）。`scripts/ict32_case.py` 改为从 `fixtures/ict32` 取数、从 `src` 导入引擎；`ict32_verify.py`、`ict32_sdk.py`、`ict32_session_test.py` 引入 `private_roots()`，支持 `ICT32_LOCAL`/`ICT32_BASELINE` 覆盖并在缺树时报明确错误。

**证据**：`python -m pytest tests/test_ict32_recompute.py -q` 为 22 passed、1 skipped；`python -B scripts/ict32_case.py` 输出 `screen` 为 `OUTCOME_CHANGED`、`watch` 为 `SUPPORT_CHANGED`，新金额均为 1,003,411,310.27 分；`python -B scripts/ict32_session_test.py`（Chromium 1248）两段 PASS——SQL 重放与移动端复核渲染、Chromium 跨标签退出与迟到响应抑制；`python -B scripts/ict32_verify.py` 核验 1,970 个基线文件、44 个模块文件、3 份依赖与 4 份披露文件。前端 `app.js` 与 `evidence.html` 的 SHA-256 与交付包原件逐字节一致。

**边界**：22 条为 `impact_rules` 纯函数断言，`adapter` 的 16 条持久化断言（幂等重放、四线程收敛、SQL 拒删、注入回滚）依赖 `os.geteuid` 等 POSIX 语义，在 Windows 上跳过，未在本次执行；`ict32_verify.py --run` 的完整九组门禁仍需私有交付树与 `pin/{W,R,I}` 三份 ZIP，未纳入仓库。未提交。
