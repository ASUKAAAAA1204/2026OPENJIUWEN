"""Byte-preserving transformation of a Markdown document title."""
from __future__ import annotations

import re


def replace_document_title(data: bytes, title: str) -> bytes:
    """Change a leading H1 only; the caller controls authorization and I/O."""
    if not title or title != title.strip() or not title.isprintable() or "#" in title:
        raise ValueError("title must be nonempty, printable plain text")
    # Validate encoding without normalizing it or re-encoding the body.
    data.decode("utf-8")
    first = re.match(rb"(?:\xef\xbb\xbf)?#[ \t]+([^\r\n]+)(?=\r\n|\n|\Z)", data)
    if first is None or not first.group(1).strip():
        raise ValueError("expected a leading Markdown H1")
    start, end = first.span(1)
    return data[:start] + title.encode("utf-8") + data[end:]
