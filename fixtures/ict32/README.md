# fixtures/ict32 冻结输入

本目录保存 ICT 3.2 复核案例的公开原件与冻结清单。`scripts/ict32_case.py` 与
`tests/test_ict32_recompute.py` 从这里取数，每份文件先按 `frozen/FROZEN-INPUTS.json`
里的 SHA-256 校验，再解析正文。

## 文件

| 文件 | 发行人 | 物理页 | 来源 |
| --- | --- | --- | --- |
| `public/original.pdf` | 688439 FY2024 原年报 | 128 | <https://static.cninfo.com.cn/finalpage/2025-04-26/1223329277.PDF> |
| `public/corrected.pdf` | 688439 FY2024 修订年报 | 128 | <https://static.cninfo.com.cn/finalpage/2026-04-30/1225266738.PDF> |
| `public/notice.pdf` | 688439 前期差错更正公告 | 1–2 | <https://static.cninfo.com.cn/finalpage/2026-04-30/1225266670.PDF> |
| `public/fy2023.pdf` | 600519 FY2023 原年报 | 63 | <https://static.cninfo.com.cn/finalpage/2024-04-03/1219506510.PDF> |

四份均为巨潮资讯网公开披露文件，合计约 10.8 MB。`frozen/FROZEN-INPUTS.json` 中
`pdfs_included: false` 记录的是**交付包原件**的状态：当时交接的 ZIP 不带 PDF，只带清单。
本仓库另附这四份原件并逐一校验摘要，两者不矛盾——清单负责声明来源与指纹，本目录负责
提供可离线核对的正本。

## 核对

```powershell
Get-FileHash fixtures/ict32/public/*.pdf -Algorithm SHA256
```

摘要应与 `frozen/FROZEN-INPUTS.json` 的 `public_documents[].sha256` 逐条相等；不一致说明
本地副本被替换，不要据此复算。

## 未随仓库提供的部分

`FROZEN-INPUTS.json` 的 `dependencies[]` 列了三份私有投影（`_core/finance_proof.py`、
`restatement_local.py`、`independent_check.py`）及其 ZIP 摘要，`included` 均为 `false`。
这三份投影的源码已收在 `tests/data/ict32/pins/` 供审阅，对应 ZIP 原件不入库，因此
`scripts/ict32_verify.py --run` 的完整九组门禁仍需私有交付树，见 `docs/ICT-3.2/交付说明.md`。

`d379` 基线不需要搬运：`git ls-tree a48a884` 可直接恢复 1,970 个文件，`verify()` 即按此
tree 逐 blob 比对。
