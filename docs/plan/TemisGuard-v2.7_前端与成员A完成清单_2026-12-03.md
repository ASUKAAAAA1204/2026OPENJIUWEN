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
