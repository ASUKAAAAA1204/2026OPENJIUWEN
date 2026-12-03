# mypy 基线（2026-12-03）

- 环境：本机 `.venv`，Python 3.14.4，mypy 2.4.1
- 命令：`python -m mypy src`
- 结果：161 errors / 48 files（检查 171 个源文件）
- 结论：mypy 未通过，本基线不进入 CI

## 已做调整

`pyproject.toml` 为可选 SDK 增加 `ignore_missing_imports`：

- `openjiuwen.*`
- `langgraph.*`
- `langchain_core.*`
- `agents.*`
- `openai.*`

## 错误集中位置

| 文件 | 数量 | 主要类型 |
| --- | --- | --- |
| `adapters/tools.py` | 19 | 平台 `resource` 属性、`Any` 参数传入 str 形参 |
| `workers/protocol.py` | 11 | `writer.call` 返回 `Any` |
| `runs/decisions.py` | 9 | 未标注返回类型与 `Any` |
| `engine/rubric.py` | 8 | 未标注返回类型 |
| `runs/lifecycle.py` | 7 | `writer.call` 返回 `Any` |
| `readings/service.py` | 7 | 未标注返回类型 |

多数错误来自可选依赖缺存根与单写者 `writer.call` 的 `Any` 返回。修复顺序建议先处理
`adapters/` 与 `workers/` 的真实类型，再按模块补返回类型；全部清零前不宣称 mypy 通过。
