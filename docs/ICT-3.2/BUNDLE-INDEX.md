# ICT 3.2 交付包索引

`docs/ICT-3.2/bundles/` 收拢 3.2 阶段收到的全部交付包，已按 SHA-256 去重（重复件 12 个已移除）。本索引只登记事实：包名、字节数、包内文件数、摘要、归类与已提取位置。

交付包原件不随仓库分发：其中 11 件含私有复跑内容，故 `bundles/` 整体列入 `.gitignore`，仅本地归档。本索引随仓库提交，包内摘要用于核对本地副本；运行仓库内代码不需要这些原件。

## 与仓库代码的对应关系

| 交付包 | 提取到仓库 | 说明 |
| --- | --- | --- |
| `D32-002-v2-local.zip` | `src/assurance_ledger/recompute/` | 复核引擎：`impact_rules.py`、`adapter.py`、`selftest.py` |
| `OpenJiuwen32-FE-L3-private.zip` | `ui/public/ict32/` | 前端静态页：`app.js`、`evidence.html` |
| `OpenJiuwen-公开年报原页-独立技术复验 (1).zip` | `fixtures/ict32/` | 四份披露 PDF 与 `FROZEN-INPUTS.json` |

其余包保留为交付档案，不作运行时依赖。仓库内可运行的复算入口是 `scripts/ict32_case.py` 与 `tests/test_ict32_recompute.py`；验收级复跑脚本另需私有树，见 `交付说明.md`。

## 清单

| # | 交付包 | 字节 | 文件数 | SHA-256 前 16 位 | 归类 | 说明 | 可公开 | 已提取至 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `agentarts-evidence-R1.zip` | 19310 | 8 | `f28f954e0b89c24c` | 平台证据 | AgentArts 侧证据与映射 | 待核对 | — |
| 2 | `D32-002-v2-local.zip` | 14268 | 6 | `7a0be6bc92af1c07` | 主线引擎 | 证据换版重算引擎 v2 | 待核对 | `src/assurance_ledger/recompute/` |
| 3 | `OJ31-Field-Replay.zip` | 12428 | 6 | `27e19c27cdb0d6c6` | 3.1 现场 | 3.1 现场回放入口与预期结果 | 待核对 | — |
| 4 | `OJ32-Field-Inputs-R1.zip` | 25362 | 25 | `7ee18b5fe2f8ad8d` | 3.2 现场 | 3.2 现场复算输入 R1 | 待核对 | — |
| 5 | `OJ32-Field-R1-Readout.zip` | 3983 | 4 | `1e1da0d84d687455` | 3.2 现场 | 3.2 现场读回与自审计 | 待核对 | — |
| 6 | `OJ32-Internal-Jury-R1.zip` | 29903 | 13 | `486b8feb3f3bfee2` | 3.2 评测 | 3.2 内部裁判题与评分器 | 待核对 | — |
| 7 | `OpenJiuwen-3.1-R1-内部冷复核 (1).zip` | 12936 | 7 | `8cdebdc933b033d7` | 3.1 复核 | 3.1 内部冷复核与聚合 | 待核对 | — |
| 8 | `OpenJiuwen-3.1-限域外审-R1-源码与合成报告 (1).zip` | 27173 | 20 | `2e0d135c311b537a` | 3.1 外审 | 3.1 限域外审源码与合成报告 | 待核对 | — |
| 9 | `OpenJiuwen-3.2-P0-首轮独立验收-私有.zip` | 51802 | 19 | `7183f663fc4739d2` | 3.2 验收 | 3.2 P0 首轮独立验收 | 否 | — |
| 10 | `OpenJiuwen-3.2-P1-独立真实计时复验.zip` | 8824 | 6 | `3c400b7e18e7baf1` | 3.2 验收 | 3.2 P1 真实计时复验 | 待核对 | — |
| 11 | `OpenJiuwen-688439前期差错-独立复跑-私有.zip` | 11534 | 4 | `76ce07913691f5bf` | 财报案例 | 688439 前期差错独立复跑 | 否 | — |
| 12 | `OpenJiuwen-ANNEX408-主表附注口径重述-独立合成证据 (1).zip` | 20864 | 11 | `4d5a24cbc6f6ec23` | 财报案例 | 主表与附注口径重述 | 待核对 | — |
| 13 | `OpenJiuwen-BOUNDARY410-两条财报切片离线复核-强对照.zip` | 18249 | 9 | `6bd977d2e0bdf8d4` | 财报案例 | 两条财报切片离线强对照 | 待核对 | — |
| 14 | `OpenJiuwen-d379-3.1-工程试用源码补丁.zip` | 100467 | 3 | `831cf92f51016369` | 3.1 基线 | 3.1 工程试用源码补丁 | 待核对 | — |
| 15 | `OpenJiuwen-d379-V2.1持久化工作台-私有复验.zip` | 46570 | 20 | `4911973cfa1f34e1` | 3.1 基线 | V2.1 持久化工作台复验 | 否 | — |
| 16 | `OpenJiuwen-d379-原生财报证据复算-私有技术 (1).zip` | 18480 | 7 | `1dbb25d12a7e16b4` | 3.1 基线 | 原生财报证据复算 | 否 | — |
| 17 | `OpenJiuwen-d379-财报V2原生工作台-私有复验.zip` | 42762 | 16 | `3d486f4ab7e0e541` | 3.1 基线 | 财报 V2 原生工作台 | 否 | — |
| 18 | `OpenJiuwen-ONBOARD411-同机首次外审与补件-可复跑证据.zip` | 45017 | 12 | `9ae96757d201e92e` | 外审流程 | 同机首次外审与补件 | 待核对 | — |
| 19 | `OpenJiuwen-R2.1a-现金身份跨截止阻断候选.zip` | 18644 | 16 | `03e598d650a44965` | 候选规则 | 现金身份跨截止阻断 | 待核对 | — |
| 20 | `OpenJiuwen-RACE412-撤权浏览器对照可执行性-只读核查.zip` | 8686 | 5 | `fb9af025537ea3c2` | 会话竞态 | 撤权浏览器对照只读核查 | 待核对 | — |
| 21 | `OpenJiuwen-V2.1-所有者重启复查-独立补件.zip` | 18426 | 7 | `aab5e995765a59b9` | 3.1 基线 | V2.1 所有者重启复查 | 待核对 | — |
| 22 | `OpenJiuwen-V31NEXT-R2-候选与合成验收 (1).zip` | 31000 | 26 | `d5bfb06a1930be76` | 候选规则 | 3.1 NEXT R2 候选与合成验收 | 待核对 | — |
| 23 | `OpenJiuwen-V31NEXT-R2.1-共同分摊候选.zip` | 22697 | 17 | `1e2a6b4c49b28f46` | 候选规则 | 3.1 NEXT R2.1 共同分摊 | 待核对 | — |
| 24 | `OpenJiuwen-V31NEXT-限域外审前端重建与联调 (1).zip` | 115242 | 42 | `7eac9befa3a166f3` | 3.1 前端 | 限域外审前端重建 | 待核对 | — |
| 25 | `OpenJiuwen-两源只读撤权-v2-冻结源码-私有复跑.zip` | 33924 | 12 | `877f3dee1b993298` | 双源隔离 | 两源只读撤权 v2 冻结源码 | 否 | — |
| 26 | `OpenJiuwen-公开年报原页-独立技术复验 (1).zip` | 5638 | 4 | `ebb795ecb2f2dbce` | 财报案例 | 公开年报原页独立复验 | 待核对 | `fixtures/ict32/public/`、`fixtures/ict32/frozen/` |
| 27 | `OpenJiuwen-前期差错-振华风光三锚窄复核-独立实验.zip` | 23955 | 9 | `03bb428e115aef14` | 财报案例 | 振华风光三锚窄复核 | 待核对 | — |
| 28 | `OpenJiuwen-历史查验与当前权限-独立离线小试.zip` | 26105 | 10 | `749b28d491f1724c` | 权限边界 | 历史查验与当前权限 | 待核对 | — |
| 29 | `OpenJiuwen-投研财报复核工作台-工程自测.zip` | 24173 | 12 | `4af6bd06813a7e6d` | 工作台 | 投研财报复核工作台自测 | 待核对 | — |
| 30 | `OpenJiuwen-竞品外审流程复现包 (1).zip` | 19503 | 14 | `b5002187db7f8d66` | 竞品 | 竞品外审流程复现 | 待核对 | — |
| 31 | `OpenJiuwen-竞品范围复核复现包.zip` | 24167 | 10 | `9062e65e2db531bf` | 竞品 | 竞品范围复核复现 | 待核对 | — |
| 32 | `OpenJiuwen-财报历史与现时授权-独立冷验回放.zip` | 9892 | 5 | `2ee80a4f82d44f20` | 权限边界 | 财报历史与现时授权 | 待核对 | — |
| 33 | `OpenJiuwen-财报原表证据V2-口径与列权限-独立候选 (1).zip` | 18801 | 8 | `89e28d09c852b042` | 财报案例 | 原表 V2 口径与列权限 | 待核对 | — |
| 34 | `OpenJiuwen-财报独立审计-V1失败与V2限域回放.zip` | 20521 | 14 | `04a1bcb1d6007136` | 财报案例 | V1 失败与 V2 限域回放 | 待核对 | — |
| 35 | `OpenJiuwen-财报证据与摘要外发安全模拟-领域独立候选.zip` | 16049 | 8 | `e9e0a2310633a7ef` | 权限边界 | 证据与摘要外发安全模拟 | 待核对 | — |
| 36 | `OpenJiuwen-限域外审四例复验.zip` | 29310 | 19 | `d84a23a89400f1b2` | 外审流程 | 限域外审四例复验 | 待核对 | — |
| 37 | `OpenJiuwen32-backend-P1-private.zip` | 38451 | 18 | `4a27e0fbb8de6959` | 3.2 后端 | 3.2 P1 后端（租约、会话、持久化） | 否 | — |
| 38 | `OpenJiuwen32-FE-L3-private.zip` | 38388 | 12 | `90e9b855771d5672` | 3.2 前端 | 3.2 L3 前端与 QA | 否 | `ui/public/ict32/` |
| 39 | `UAT-S3-v1.0.md` | 8208 | 1 | `0272a8498b3594da` | 验收脚本 | 场景 S3 用户验收脚本 | 待核对 | — |

「可公开」列只判断包名是否自带私有标记。标为「待核对」的包在对外发布前仍需逐个核对包内
第三方内容、个人信息与签署凭据，索引本身不构成脱敏结论。

## 附录：完整摘要

在 `docs/ICT-3.2/bundles/` 目录下可直接核对：

~~~sh
sha256sum -c <(sed 's/^/\  /' 本文件附录)   # 仅示意；Windows 用 Get-FileHash -Algorithm SHA256
~~~

```text
f28f954e0b89c24c31fd160f5ce704235d47efd80bbbeb3798430a1fe3351d53  agentarts-evidence-R1.zip
7a0be6bc92af1c0745db4703d629d7e6424f215520ee794c6a8bb0323a92942b  D32-002-v2-local.zip
27e19c27cdb0d6c6ffd5919b465359018e2188b02e9f936949bc75a544c1e8b1  OJ31-Field-Replay.zip
7ee18b5fe2f8ad8d325f4b2f5e527c5e5f34533de5ef9d654f6d97e24667c697  OJ32-Field-Inputs-R1.zip
1e1da0d84d6874559bb30c952a4520387d3c363787c7f9a166cb9523e00587c0  OJ32-Field-R1-Readout.zip
486b8feb3f3bfee2778d6fce51f37891c519a345e6c321399380b27adbe380fd  OJ32-Internal-Jury-R1.zip
8cdebdc933b033d707e25bfd2f7c95ff5fac3b6074ab034c3b2e48b7e2a7fb32  OpenJiuwen-3.1-R1-内部冷复核 (1).zip
2e0d135c311b537add494e4078145d36ad56526d6372bd5a6b7070f639780bfd  OpenJiuwen-3.1-限域外审-R1-源码与合成报告 (1).zip
7183f663fc4739d2ff6d07b7f3d1aad256ec9288cc910cf2401693cb45cb3a57  OpenJiuwen-3.2-P0-首轮独立验收-私有.zip
3c400b7e18e7baf1a54e3789d6a428c9dc55d9bb991a0be015ff98c15f681c1a  OpenJiuwen-3.2-P1-独立真实计时复验.zip
76ce07913691f5bfe7e151bd9b5c1339085368c25ba955e907105dc113d21a34  OpenJiuwen-688439前期差错-独立复跑-私有.zip
4d5a24cbc6f6ec23127fbdd7605de38d1ad34dec4ce42306029aa8ee54eeda00  OpenJiuwen-ANNEX408-主表附注口径重述-独立合成证据 (1).zip
6bd977d2e0bdf8d4876391ee363269be074dad0811b08b3e46c7afb6c4450466  OpenJiuwen-BOUNDARY410-两条财报切片离线复核-强对照.zip
831cf92f51016369828fe6a5138b37d09fe0c1873c942c872463cbc107602aa9  OpenJiuwen-d379-3.1-工程试用源码补丁.zip
4911973cfa1f34e1897eb78786452b59535d685a7aafad7af308f25a1e121687  OpenJiuwen-d379-V2.1持久化工作台-私有复验.zip
1dbb25d12a7e16b424d76b3ded3a97076b36e0c4b82aa05e3cb11c5932554dc0  OpenJiuwen-d379-原生财报证据复算-私有技术 (1).zip
3d486f4ab7e0e5416341fddf822e66083fd5c4414e9d0012feb37bbed6740c96  OpenJiuwen-d379-财报V2原生工作台-私有复验.zip
9ae96757d201e92ebe854982a5b3d3c32268e07c92d53404ec6e00dfbbde3383  OpenJiuwen-ONBOARD411-同机首次外审与补件-可复跑证据.zip
03e598d650a44965d0c2e7b9d7771e73d0bd94edff99e7451beaaa93be4df518  OpenJiuwen-R2.1a-现金身份跨截止阻断候选.zip
fb9af025537ea3c28c16bc9c5218d082fc07ba03d839d0e0d44163b5fe6f9d3d  OpenJiuwen-RACE412-撤权浏览器对照可执行性-只读核查.zip
aab5e995765a59b9347ceb2dd3cfd092f45c9647b815bf1525c302fc6596fc73  OpenJiuwen-V2.1-所有者重启复查-独立补件.zip
d5bfb06a1930be7669be9cea7c4b803e2ec0af3cc0a895604cdfc74bb046e225  OpenJiuwen-V31NEXT-R2-候选与合成验收 (1).zip
1e2a6b4c49b28f460cbff2ede42afed0b9461e7f72ac3becd142a31abfece3ce  OpenJiuwen-V31NEXT-R2.1-共同分摊候选.zip
7eac9befa3a166f3e5e141dc533bfad2293b140fc0e69fc22e1be177c7d553ec  OpenJiuwen-V31NEXT-限域外审前端重建与联调 (1).zip
877f3dee1b993298fb03f41a55b5f456cce16c5349e9df46eb4f54f3e2ca4f66  OpenJiuwen-两源只读撤权-v2-冻结源码-私有复跑.zip
ebb795ecb2f2dbcef6a0a1aa398bac442bb70d4e6fa27fc6c614e8fd99a50bf2  OpenJiuwen-公开年报原页-独立技术复验 (1).zip
03bb428e115aef145892d367287f7b5ab0421b6296b3867d764b7022122ef4ef  OpenJiuwen-前期差错-振华风光三锚窄复核-独立实验.zip
749b28d491f1724c7ee129b902a3dfca603f85246a18dbbf1776929667fb0050  OpenJiuwen-历史查验与当前权限-独立离线小试.zip
4af6bd06813a7e6d9f681da2694967d6ea19c93be32ce96a1375925f6ab522b2  OpenJiuwen-投研财报复核工作台-工程自测.zip
b5002187db7f8d66594e3906959ad39e22bc6b774f62ebe6e83edbaa4b338c10  OpenJiuwen-竞品外审流程复现包 (1).zip
9062e65e2db531bf6ba4b0daf8f1b1638994af64628a047424331d18fde5062f  OpenJiuwen-竞品范围复核复现包.zip
2ee80a4f82d44f20fc7c0f511dab95ba96d8b26fa7a7ed0968946304a356b8b9  OpenJiuwen-财报历史与现时授权-独立冷验回放.zip
89e28d09c852b042a9fc688a0aa65cf11b7567324e072353865f0656df43a919  OpenJiuwen-财报原表证据V2-口径与列权限-独立候选 (1).zip
04a1bcb1d60071362f596cb90ba010c533e7e57e9d7d13caf7134ef231c6c80e  OpenJiuwen-财报独立审计-V1失败与V2限域回放.zip
e9e0a2310633a7ef5ae5f9513fcd50df23812ccd7ae07f0b653297c73a8c8979  OpenJiuwen-财报证据与摘要外发安全模拟-领域独立候选.zip
d84a23a89400f1b2887ee55a09f93b5e56f750f3e95f0272dfc305755be7660a  OpenJiuwen-限域外审四例复验.zip
4a27e0fbb8de695926fd303365d920397b37bd776c7276c395f3439639048353  OpenJiuwen32-backend-P1-private.zip
90e9b855771d5672d168fa0df21752a5a24e569bc42c09ae91d18d066d7f230b  OpenJiuwen32-FE-L3-private.zip
0272a8498b3594da0078bf289de85b011ce0507c5b06898b955a5baadffb05ef  UAT-S3-v1.0.md
```
