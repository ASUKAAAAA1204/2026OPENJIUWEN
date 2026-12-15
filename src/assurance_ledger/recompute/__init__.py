"""证据换版后的反事实重算引擎（ICT 3.2 主线）。

从 ICT-3.2 交付包 D32-002-v2-local 迁入，保持原有输入输出契约：
- `impact_rules.reduce_event(event)`：纯函数，输入冻结事件与历史判断，输出复核清单。
- `adapter`：把同一事件幂等地落盘到 SQLite（event_archive / decision_history / review_queue）。

边界：只登记「哪条旧判断需要重看、缺什么、谁负责」，不通知真实人员、不改原判、
不做审批与支付指令。撤证时不推定反事实金额，只返回 REVIEW_REQUIRED。
"""

from . import impact_rules  # noqa: F401

__all__ = ["impact_rules"]
