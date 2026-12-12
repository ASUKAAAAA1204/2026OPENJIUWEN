"""Isolated real SDK worker with only the remote model response replaced."""
import ipaddress
import os
import sys
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlsplit

if any(find_spec(name) is None for name in ('dotenv', 'rfc8785')):
    sys.path.append(str(Path(__file__).resolve().parents[2] / '.venv-m0-current-api/Lib/site-packages'))

from assurance_ledger.adapters import file_turn
from assurance_ledger.workers.main import main


async def fixture_step(_settings, task, tools, history=()):
    if task == "本机对话验收：确认第二条消息已收到":
        return file_turn.ModelStep("local-fixed-sdk-test", "第二条合成消息已收到。")
    cases = {
        "本机对话验收：创建一份自行命名的说明": ("write_file", {
            "path": "worker-chosen-note.md", "content": "# 原标题\r\n正文不参与之后的提示。\r\n",
        }),
        "本机对话验收：把刚才那份说明的标题改成验收通过": ("edit_markdown_title", {
            "path": "@previous-markdown", "title": "验收通过",
        }),
        "本机对话验收：删除隔离测试文件": ("delete_file", {"path": "browser-sdk-proof.txt"}),
        "本机对话验收：查询 Git 版本": ("run_command", {"argv": ["git", "--version"]}),
        "本机对话验收：发布到隔离裸库": ("git_publish", {
            "remote": "fixture", "branch": "review", "force": False,
        }),
    }
    if task in cases:
        name, args = cases[task]
        if name not in tools:
            raise file_turn.ModelTurnError("Fixture tool is not registered")
        return file_turn.ModelStep("local-fixed-sdk-test", "", "browser_sdk_call", args, name)
    if task not in ("本机联调：登记测试任务，不启动模型或工具",
                    "本机对话验收：写入隔离测试文件") or "write_file" not in tools:
        raise file_turn.ModelTurnError("Not an isolated browser test task")
    return file_turn.ModelStep("local-fixed-sdk-test", "", "browser_sdk_call", {
        "path": "browser-sdk-proof.txt", "content": "local SDK receipt",
    }, "write_file")


if __name__ == "__main__":
    central = urlsplit(os.environ["CENTRAL_URL"])
    if central.scheme != "http" or not ipaddress.ip_address(central.hostname).is_loopback:
        sys.exit("This test worker only accepts a loopback central service")
    workspace = Path(os.environ["RUN_ROOT"]).resolve(strict=True)
    if workspace.name != "workspaces" or not workspace.parent.name.startswith("ui-a-closed-"):
        sys.exit("This test worker requires the isolated browser harness workspace")
    os.environ.update(MODEL_API_KEY="local-fixed-not-a-provider-key",
                      MODEL_BASE_URL="https://api.deepseek.com",
                      MODEL_NAME="deepseek-flash", MODEL_TIMEOUT_SECONDS="60",
                      MODEL_MAX_TOKENS="1024", MODEL_ENV_FILE=os.devnull)
    file_turn.deepseek_step = fixture_step
    raise SystemExit(main())
