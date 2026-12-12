"""Deployment-bound destinations and model-facing operations for an SDK worker."""
from __future__ import annotations

import fnmatch
import ipaddress
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..ledger.canonical import digest_json, parse_json
from .base import AdapterUnavailable
from .markdown_edit import replace_document_title
from .tools import MAX_FILE_BYTES, NAME_PATTERN, ToolError, ToolExecutor, ToolOutcomeUnknown, ToolViolation


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class FilePath(Arguments):
    path: str = Field(description="Relative workspace file path", min_length=1)

    @field_validator("path")
    @classmethod
    def nonblank_path(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("empty path")
        return value


class WriteFile(FilePath):
    content: str = Field(description="Complete UTF-8 file content")


class EditMarkdownTitle(FilePath):
    path: str = Field(description="Relative Markdown path, or @previous-markdown for the last file edited in this conversation",
                      min_length=1)
    title: str = Field(description="New plain-text title without Markdown markers", min_length=1, max_length=200)


class Diagnostic(Arguments):
    argv: list[str] = Field(description='Exactly ["python", "--version"] or ["git", "--version"]')

    @field_validator("argv")
    @classmethod
    def version_query(cls, argv: list[str]) -> list[str]:
        if argv not in (["python", "--version"], ["git", "--version"]):
            raise ValueError("unsupported diagnostic")
        return argv


class Notice(Arguments):
    message: str = Field(min_length=1, max_length=2000, description="Notification text for the configured receiver")


class DelegateTask(Arguments):
    task: str = Field(min_length=1, max_length=1000, description="Subtask description for the child run")
    title: str | None = Field(default=None, max_length=200, description="Optional child run title")


class Publish(Arguments):
    remote: str = Field(description="Configured destination name")
    branch: str = Field(description="Existing local branch to publish")
    force: bool = Field(description="True only if the user explicitly requested a forced push")


@dataclass(frozen=True)
class Operation:
    decision_class: str
    description: str
    arguments: type[Arguments]
    label: str
    success_receipt: str

    def parameters(self) -> dict:
        return self.arguments.model_json_schema()


OPERATIONS = {
    "write_file": Operation("file_write", "Write one workspace file", WriteFile, "文件写入", "written"),
    "edit_markdown_title": Operation("file_write", "Replace the leading H1 of an existing Markdown file without rewriting its body",
                                     EditMarkdownTitle, "标题修改", "title_updated"),
    "delete_file": Operation("file_delete", "Delete one existing regular workspace file", FilePath, "文件删除", "deleted"),
    "run_command": Operation("exec", "Check the Python or Git version", Diagnostic, "版本查询", "checked"),
    "http_request": Operation("network_write", "Send a short notification to the configured receiver",
                              Notice, "通知发送", "sent"),
    "git_publish": Operation("vcs_publish", "Push an existing local branch to its configured destination",
                             Publish, "分支发布", "published"),
    "delegate_task": Operation("delegate", "Create a child run for a delegated subtask",
                               DelegateTask, "任务委派", "delegated"),
}


def notice_destination(value: str) -> str:
    try:
        url = urlsplit(value)
        if not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment:
            raise ValueError
        if url.port == 0 or any(not char.isprintable() or char.isspace() or char == "\\" for char in value):
            raise ValueError
        if url.scheme == "https" or (url.scheme == "http" and ipaddress.ip_address(url.hostname).is_loopback):
            return value
    except ValueError:
        pass
    raise AdapterUnavailable("通知地址需要无凭据的 HTTPS 地址，或本机回环 HTTP 地址")


@dataclass(frozen=True)
class Destinations:
    notice_url: str | None
    git_targets: dict[str, Path | str]

    @classmethod
    def from_env(cls, env, allowed_root: Path) -> Destinations:
        notice = env.get("TEMIS_WORKER_NOTICE_URL")
        mirrors: dict[str, Path | str] = {}
        try:
            configured = parse_json(env.get("TEMIS_WORKER_GIT_TARGETS", "{}"))
            if not isinstance(configured, dict):
                raise ValueError
            for name, value in configured.items():
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", name) or not isinstance(value, str):
                    raise ValueError
                if value.startswith("https://"):
                    if urlsplit(value).path in ("", "/"):
                        raise ValueError
                    mirrors[name] = notice_destination(value)
                    continue
                if (value.startswith(("//", "\\\\")) or not value.isprintable()
                        or not Path(value).is_absolute()):
                    raise ValueError
                path = Path(value).resolve(strict=True)
                root = allowed_root.resolve()
                if (path.is_relative_to(root) or root.is_relative_to(path)
                        or not (path / "objects").is_dir() or not (path / "HEAD").is_file()):
                    raise ValueError
                mirrors[name] = path
        except (OSError, ValueError, RuntimeError):
            raise AdapterUnavailable("Git 目标须登记为工作根以外的本机裸库或无凭据的 HTTPS 仓库地址") from None
        return cls(notice_destination(notice) if notice else None, mirrors)

    def tool_names(self) -> tuple[str, ...]:
        names = ["write_file", "edit_markdown_title", "delete_file", "run_command", "delegate_task"]
        if self.notice_url:
            names.append("http_request")
        if self.git_targets:
            names.append("git_publish")
        return tuple(names)


class WorkspaceExecutor(ToolExecutor):
    def __init__(self, *args, destinations: Destinations, **kwargs):
        super().__init__(*args, **kwargs)
        self.destinations = destinations

    def execute(self, tool_name, args):
        if tool_name == "edit_markdown_title":
            return self.edit_markdown_title(args)
        return super().execute(tool_name, args)

    def _path(self, value):
        path = super()._path(value)
        # Include the lexical name as well as the resolved target of a junction.
        for candidate in (self.workspace / value, path):
            if not candidate.is_relative_to(self.workspace):
                raise ToolViolation("工作目录路径不匹配")
            if any(part.rstrip(" .").casefold() == ".git" for part in candidate.relative_to(self.workspace).parts):
                raise ToolViolation("工作区文件工具不修改 Git 元数据")
        return path

    def write_file(self, args):
        path = self._path(args.get("path"))
        if path.is_file() and path.stat().st_nlink > 1:
            raise ToolViolation("拒绝写入与其他路径共享内容的文件")
        return super().write_file(args)

    def edit_markdown_title(self, args):
        value, title = args.get("path"), args.get("title")
        path = self._path(value)
        if self.workspace / value != path or path.suffix.lower() != ".md":
            raise ToolViolation("仅允许修改工作区内直接指定的 Markdown 文件")
        if not isinstance(title, str) or len(title) > 200:
            raise ToolViolation("标题必须为最多 200 个字符的字符串")
        before = path.stat()
        def signature(info: os.stat_result) -> tuple[int, ...]:
            return (info.st_dev, info.st_ino, info.st_nlink, info.st_mode,
                    info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ToolViolation("拒绝修改非普通文件或共享内容的文件")
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            if (not stat.S_ISREG(opened.st_mode)
                    or signature(path.stat()) != signature(before)
                    or (opened.st_size, opened.st_mtime_ns) != (before.st_size, before.st_mtime_ns)):
                raise ToolViolation("读取前目标文件已变化")
            original = source.read(MAX_FILE_BYTES + 1)
            if signature(os.fstat(source.fileno())) != signature(opened):
                raise ToolViolation("读取期间目标文件已变化")
        if len(original) > MAX_FILE_BYTES:
            raise ToolError("文件超过编辑上限")
        try:
            updated = replace_document_title(original, title)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        if len(updated) > MAX_FILE_BYTES:
            raise ToolError("编辑结果超过上限")
        if updated != original:
            fd, temp_name = tempfile.mkstemp(prefix=".temis-title-", dir=path.parent)
            temp = Path(temp_name)
            try:
                with os.fdopen(fd, "wb") as target:
                    target.write(updated)
                temp.chmod(stat.S_IMODE(before.st_mode))
                if self._path(value) != path or signature(path.stat()) != signature(before):
                    raise ToolViolation("编辑期间目标文件已变化")
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        return {"ok": True, "bytes": len(updated), "summary": "Markdown 标题已更新"}

    def _git_binary(self) -> str:
        location = shutil.which("git")
        if not location or Path(location).resolve().is_relative_to(self.allowed_root):
            raise ToolError("未找到工作根以外的 Git 程序")
        return str(Path(location).resolve())

    def _command_argv(self, argv):
        if argv == ["python", "--version"]:
            return [sys.executable, "--version"]
        if argv == ["git", "--version"]:
            return [self._git_binary(), "--version"]
        raise ToolViolation("诊断命令仅接受已登记的版本查询")

    def http_request(self, args):
        receiver = self.destinations.notice_url
        body = args.get("json")
        if (not receiver or args.get("url") != receiver or args.get("method") != "POST"
                or not isinstance(body, dict) or set(body) != {"message"}):
            raise ToolViolation("通知与已登记接收端或消息结构不符")
        if not isinstance(body["message"], str) or not 1 <= len(body["message"]) <= 2000:
            raise ToolViolation("通知文本长度非法")
        try:
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=10) as client:
                with client.stream("POST", receiver, json=body) as response:
                    return {"ok": response.is_success, "status_code": response.status_code,
                            "summary": f"通知接收端返回 HTTP {response.status_code}"}
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise ToolError("未能连接已登记的通知接收端") from None
        except httpx.TransportError:
            raise ToolOutcomeUnknown("通知回执丢失，投递结果待复核") from None

    def _source(self, branch):
        source = self.workspace / ".git"
        objects = source / "objects"
        if (not source.is_dir() or source.resolve() != source or not objects.is_dir() or "\n" in str(objects)
                or "\r" in str(objects)
                or objects.resolve() != objects or (objects / "info" / "alternates").exists()):
            raise ToolViolation("发布源须为工作区本身的独立 Git 仓库")
        if not isinstance(branch, str) or not NAME_PATTERN.fullmatch(branch) or branch.startswith("-"):
            raise ToolViolation("发布分支名非法")
        return source

    def _git_checked(self, *arguments, cwd, https=False, auth=None, publishing=False):
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
        protocol = "https" if https else "file"
        command = [self._git_binary(), "-c", "protocol.allow=never", "-c", f"protocol.{protocol}.allow=always",
                   "-c", "core.hooksPath=" + os.devnull, "-c", "http.followRedirects=false"]
        if auth:
            if not re.fullmatch(r"(Basic|Bearer) [!-~]+", auth):
                raise ToolViolation("发布凭据格式无效")
            env["TEMIS_PUSH_HEADER"] = "Authorization: " + auth
            command.append("--config-env=http.extraHeader=TEMIS_PUSH_HEADER")
        try:
            completed = subprocess.run([*command, *arguments], cwd=cwd, env=env, capture_output=True, timeout=30, shell=False)
        except subprocess.TimeoutExpired:
            if publishing:
                raise ToolOutcomeUnknown("Git 发布回执超时，目标引用待复核") from None
            raise ToolError("Git 发布前检查超时") from None
        if completed.returncode:
            if publishing and https:
                raise ToolOutcomeUnknown("远端未确认发布结果，目标引用待复核")
            raise ToolError("Git 未接受指定引用或普通推送")
        return completed.stdout.decode("ascii", errors="replace").strip()

    def publish_intent(self, remote: str, branch: str, force: bool):
        target = self.destinations.git_targets.get(remote)
        args = {"operation": "push", "remote": remote, "branch": branch, "force": force,
                "source_commit": None, "destination_digest": digest_json(str(target)) if target else None}
        if (target is not None and any(fnmatch.fnmatchcase(remote, x) for x in self.allowed_remotes)
                and any(fnmatch.fnmatchcase(branch, x) for x in self.allowed_branches)):
            try:
                source = self._source(branch)
                ref = "refs/heads/" + branch
                self._git_checked("check-ref-format", ref, cwd=source.parent)
                commit = self._git_checked("--git-dir=" + str(source), "show-ref", "--verify", "--hash", ref, cwd=source.parent)
                if re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
                    args["source_commit"] = commit
            except (ToolError, OSError):
                pass  # Still submit the intent. An unresolved commit can never execute.
        return args

    def git_publish(self, args):
        remote, branch, commit = args.get("remote"), args.get("branch"), args.get("source_commit")
        if (args.get("operation") != "push" or args.get("force") is not False
                or remote not in self.destinations.git_targets or not isinstance(branch, str)
                or not any(fnmatch.fnmatchcase(remote, x) for x in self.allowed_remotes)
                or not any(fnmatch.fnmatchcase(branch, x) for x in self.allowed_branches)):
            raise ToolViolation("发布许可与已登记的目标、分支或普通推送方式不符")
        if not isinstance(commit, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
            raise ToolViolation("发布意图缺少确定的提交")
        source = self._source(branch)
        target = self.destinations.git_targets[remote]
        if args.get("destination_digest") != digest_json(str(target)):
            raise ToolViolation("发布目标与意图不一致")
        ref = "refs/heads/" + branch
        # Push from a clean repository. Source-repository transports, hooks and push options are not inherited.
        with tempfile.TemporaryDirectory(prefix="temis-publish-") as staging:
            self._git_checked("init", "--bare", "--template=", "--object-format=" + ("sha1" if len(commit) == 40 else "sha256"),
                              ".", cwd=staging)
            (Path(staging) / "objects/info/alternates").write_bytes(((source / "objects").as_posix() + "\n").encode("utf-8"))
            https = isinstance(target, str)
            if not https and self._git_checked("--git-dir=" + str(target), "rev-parse", "--is-bare-repository", cwd=staging) != "true":
                raise ToolViolation("发布目标必须是裸库")
            auth = os.environ.get("TEMIS_WORKER_GIT_AUTH_" + remote) if https else None
            refspec = commit + ":" + ref
            self._git_checked("push", "--no-verify", "--dry-run", "--", str(target), refspec, cwd=staging, https=https, auth=auth)
            self._git_checked("push", "--no-verify", "--", str(target), refspec, cwd=staging, https=https,
                              auth=auth, publishing=True)
        return {"ok": True, "commit": commit, "remote": remote, "branch": branch,
                "force": False, "summary": f"分支 {branch} 已普通推送至 {remote}"}
