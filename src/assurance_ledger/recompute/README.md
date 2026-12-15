# D32-002 v2 · 更正后的人工复核清单

本机试验件，按《证据换版后的人工复核 · 业务契约 R1》（SHA-256 42ab790cbd82d0ecc30f1bd422a364f52f88ab008c7a54ea3d6b34983e1c3361）实施。v2.1 只补充人工续办说明，不改变代码或协议。用途是让财报复核人员或工程付前内审人员知道哪条旧判需要重看、哪项依据变了及谁在登记表中负责。清单仅登记，不通知真实人员，不重签、不改原判、无支付或审批指令。

## 离线复跑

Python 3.11+，Linux、标准库。仅接上游已核准的单一范围，不接受把陌生文件当作经授权的事实。本目录从交付包 `D32-002-v2-local.zip` 迁入，去重后的包摘要见 `docs/ICT-3.2/BUNDLE-INDEX.md`。在原位运行时：

~~~sh
python3 -B selftest.py
work="$(mktemp -d)"
python3 -B adapter.py "$work/queue.sqlite" < 已核输入.json
~~~

作为仓库包使用时（`src` 在 `PYTHONPATH`）：`python -m pytest tests/test_ict32_recompute.py`，或 `from assurance_ledger.recompute import selftest; selftest.main(pathlib.Path(tmp))`。

请使用当前用户有权保管且非其他用户可写的独立目录（建议 0700），队列文件为本用户 0600 且不经符号链接访问。每次只向标准输入送一个 UTF-8 JSON 对象；退出 0 且本次 stdout 可读、event_id / revision / source_digest / history_digest 与请求完全相符才表示本次取得结果。失败时 stdout 为空、stderr 给“待人工补核”及固定原因，不能把上次文件当新结论。调用方若在提交后、取回前断连，先用同一输入复查，不复制发起另一事件。输入与输出规范详见同版契约。运行不需要 SDK、网络、原比赛资料或个人信息。自测只用虚构例子，独立裁判题、预期答案和评分器均不在本目录。

## 边界与判定

1. 来源授权、有效证书、覆盖范围、历史与原证据真实归属、组织分派及版本号是**上游核验前提**。本机校验明细、严格字段与摘要，不认证现实身份或证明材料已签发。输入至多 4 MiB、2,000 条原判、各册 20,000 行、金额为安全整数分；限制为小型本机试验，不声称实时或规模部署。保管目录及其上级均须受信任；本地 SQLite 不是防管理员篡改的账本。
2. 财报只对一个已经核正的单元广播：主体、报表年、口径、表、行、所列期间、币种七项一致，并且原金额与旧判吻合，才按 GTE 重算。旧决定日期不屏蔽新公告。修订号本身无效，同一锚和同一内容不会命中；同一原件金额自相矛盾则整批拒绝；明确新锚替代且门槛结论没变，标 SUPPORT_CHANGED。仅撤回该单元证据时须补 VALID_CELL_ATTESTATION，金额为 null。
3. 工程限于 3.1 规则中范围完整、归属已确认的子集。单合同、同币种、从有效起日到各自截止日（含当天）；一册内同编号、日期、金额完全一致计一次，冲突就停，异编号即使同额也逐笔算。新册完整替代而非累加；变序或重复不算变更，同额对冲或换号则按组成变化核查。新上限 = 审定额 − 留置额 − 截止日累计实付，草稿额 ≤ 上限只是试算结果。撤销覆盖声明时不从旧册推定上限，缺 FULL_PERIOD_LEDGER，金额为 null。截点不在声称的覆盖范围内、资料不完整或多合同拆分归属不明，应先人工核清，不对这一范围出具空清单。
4. 仅原结论真假改变标 OUTCOME_CHANGED；已知支持材料改变但真假不变标 SUPPORT_CHANGED；两种都只给核对值。明确撤证须 REVIEW_REQUIRED，不能用零代替未知。责任人严格取 assignment，未登记为 unassigned；author_ref 不是兜底人。授权与实际签批留给外部有资格的人。
5. 原始凭证事实：688439 [原报 P128](https://static.cninfo.com.cn/finalpage/2025-04-26/1223329277.PDF#page=128)、[公告 P2](https://static.cninfo.com.cn/finalpage/2026-04-30/1225266670.PDF#page=2)、[修订报 P128](https://static.cninfo.com.cn/finalpage/2026-04-30/1225266738.PDF#page=128)。两份合并利润表中，“营业总收入”和“其中：营业收入”两行的 2024 本期金额均从 1,063,107,423.37 元变为 1,003,411,310.27 元；这两行的 2023 比较金额均仍为 1,297,124,405.47 元。一次只传一个单元，另一行不在本事件不代表该行未更正。不能把特定比较列的数值不变说成整份报告未变。

## 审计和人工续办（v2.1）

- event_archive 保存来源、分派快照和完整输入指纹；decision_history 保留每一判的原始对象与顺序；review_queue 是真实本地复核实体表，并非额外镜像。事务使用 BEGIN IMMEDIATE，提交后才返回。对成功事件再次请求时，重新核对原始输入、原判、每一条待办及稳定 review_id，不能无声覆盖。只保证同 event_id / revision 下的同一决策不会重复入列，**不同事件 ID 不做业务去重**。
- 独立核对时，以 SQLite 只读 URI 打开同一文件，按 event_id、revision 取 event_archive；从 decision_history 按 ordinal 还原完整数组，复核 history_digest；按 decision_id 关联 review_queue 核对 owner_ref 和金额。未命中时历史仍在，清单为空。示例只读取一个已获准的事件，参数由核对人员绑定：

~~~sql
SELECT scenario,source_digest,history_digest,input_digest
FROM event_archive WHERE event_id=? AND revision=?;
SELECT h.decision_id,h.history_json,q.review_id,q.owner_ref,q.impact_kind,q.minimal_missing,q.new_amount_minor
FROM decision_history h LEFT JOIN review_queue q USING(event_id,revision,decision_id)
WHERE h.event_id=? AND h.revision=? ORDER BY h.ordinal;
~~~

- 固定一事件一快照。第二版本即使递增也没有可核链，必须暂停。上游获授权人员先查原记录，逐项比财报七维键及前次 corrected_sha256 与本次 anchor_sha256、公告和页码；工程看合同、期间和前次新册与本次旧册逐笔去重后是否相符。确认更正范围、权限、签名和唯一变更编号，在上游登记关联的两组事件键、摘要、操作人与时间。有冲突先补核，完全确认后才可作为新的独立已核事件处理。**新事项不替代未结旧项**。这里没有跨事件权威链、自动续办或全局幂等；未来带签名的 previous_digest 和原子版本推进须另审。
- 28 条自建检查仅验证局部功能。另需隔离的真值和等输入强基线核对：漏列、误列、错归属、错金额、旧判被更改、重启重复或任何越权均判失败。没有强基线或差异不显著时，不能由通过率推导同类竞争优势、节省工时、市场价值或参赛许可。
