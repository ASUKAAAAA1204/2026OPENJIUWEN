"""Local detection of common private values before sending model input."""

import re
from unicodedata import normalize


PRIVATE_TEXT_PATTERNS = (
    ("邮箱", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("手机号", re.compile(r"(?<![A-Za-z0-9_-])(?:(?:\+|00)?86[ -]?)?1[3-9][0-9]{9}(?![A-Za-z0-9_-])")),
    ("访问凭据", re.compile(
        r"(?<![A-Za-z0-9_])"
        r"(?:Bearer[ \t]+[A-Za-z0-9._~+/-]{16,}={0,2}|"
        r"(?:sk-|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{16,})(?![A-Za-z0-9_-])",
        re.IGNORECASE | re.ASCII,
    )),
)


def private_text_kinds(text: str) -> tuple[str, ...]:
    normalized = normalize("NFKC", text)
    return tuple(kind for kind, pattern in PRIVATE_TEXT_PATTERNS if pattern.search(normalized))
