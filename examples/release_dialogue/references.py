"""批次是字符串。只允许完整匹配，不能添加前缀、删零或从长编号里截取子串。"""
from __future__ import annotations

import re
import unicodedata

KEY = r"[A-Z0-9][A-Z0-9_-]{0,63}"
LABEL = r"(?:发布批次|批次|补发单|发布单|批号)(?:编号|号|ID)?"
# 保留斜线、点和百分号，防止把版本、路径或比例的一部分当成编号。
TOKEN = re.compile(r"[A-Z0-9_./%+-]+")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).upper().strip()


def explicit_ref(text: str, awaiting: bool) -> str:
    """只有整句话是在提交一个编号时才直接查。带修饰、否定、反问的句子交给模型。"""
    text = normalize(text).rstrip("。!")
    given = re.fullmatch(r"(?:请|帮我)?(?:查一下|核对|重查|查)?\s*" + LABEL
                         + r"\s*(?:是|为)?\s*[:=]?\s*([A-Z0-9_./%+-]+)", text)
    if given:
        return given.group(1)
    if awaiting and re.fullmatch(r"(?:R?[0-9]+)", text):
        return text
    return ""


def references(text: str, proposed: str, known: set[str], awaiting: bool) -> set[str]:
    """语境里出现过的批次及本轮候选，模型提出的值仍须匹配原文中的完整编号。"""
    words = TOKEN.findall(text)
    labelled = re.search(LABEL, text) is not None
    return {w for w in words if re.fullmatch(KEY, w) and (
        w in known or re.fullmatch(r"R\d+", w) or
        (labelled and any(c.isdigit() for c in w) and not re.fullmatch(r"T\d+", w)) or
        (w == proposed and (labelled or awaiting or not w.isdigit() or text == w))
    )}
