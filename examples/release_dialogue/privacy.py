"""只为模型构造一份去掉常见隐私字段的文本。会话状态仍留在本机。"""
from __future__ import annotations

import re
from unicodedata import normalize

from assurance_ledger.adapters.model_privacy import PRIVATE_TEXT_PATTERNS


CONTACT = "[[CONTACT]]"


def mask_private_values(text: str) -> str:
    normalized = normalize("NFKC", text)
    masked = normalized
    for kind, pattern in PRIVATE_TEXT_PATTERNS:
        masked = pattern.sub(f"〔已隐藏{kind}〕", masked)
    return text if masked == normalized else masked


def model_text(text: str, *contacts: str) -> str:
    names = sorted(set(contacts) - {""}, key=len, reverse=True)
    if names:
        names_pattern = "|".join(re.escape(name) for name in names)
        text = re.sub(rf"(?<![A-Za-z])(?:{names_pattern})(?![A-Za-z])", CONTACT, text,
                      flags=re.IGNORECASE | re.ASCII)
    return mask_private_values(text)
