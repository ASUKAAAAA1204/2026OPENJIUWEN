import pytest

from assurance_ledger.adapters.markdown_edit import replace_document_title
from assurance_ledger.adapters.tools import ToolViolation
from assurance_ledger.adapters.workspace_tools import Destinations, WorkspaceExecutor


@pytest.mark.parametrize("ending", [b"\r\n", b"\n"])
def test_title_edit_preserves_bom_line_endings_and_unseen_body(ending):
    body = ending + b"\tunchanged  " + ending + b"# Old" + ending
    assert replace_document_title(b"\xef\xbb\xbf# Old" + body, "验收通过") == (
        b"\xef\xbb\xbf# " + "验收通过".encode() + body
    )


@pytest.mark.parametrize("data,title", [
    (b"text\n# Heading", "New"),
    (b"# Old\nbody", "Injected\nbody"),
    (b"# Old\n\xff", "New"),
    (b"# Old\nbody", "# New"),
])
def test_title_edit_rejects_unsupported_document_or_title(data, title):
    with pytest.raises(ValueError):
        replace_document_title(data, title)


def test_executor_only_replaces_title_and_does_not_return_body(tmp_path):
    target = tmp_path / "memo.md"
    body = b"\r\nprivate body\r\n"
    target.write_bytes(b"# Old" + body)
    executor = WorkspaceExecutor(tmp_path, tmp_path, destinations=Destinations(None, {}))
    result = executor.edit_markdown_title({"path": "memo.md", "title": "New"})
    assert target.read_bytes() == b"# New" + body
    assert "private body" not in str(result)
    assert list(tmp_path.iterdir()) == [target]
    with pytest.raises(ToolViolation):
        executor.edit_markdown_title({"path": ".git/config.md", "title": "New"})
