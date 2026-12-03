"""Isolated real SDK worker with only the remote model response replaced."""
import ipaddress
import os
import sys
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlsplit

if find_spec('dotenv') is None:
    sys.path.append(str(Path(__file__).resolve().parents[2] / '.venv-m0-current-api/Lib/site-packages'))

from assurance_ledger.adapters import file_turn
from assurance_ledger.workers.main import main


async def fixture_step(_settings, task):
    if task != "本机联调：登记测试任务，不启动模型或工具":
        raise file_turn.ModelTurnError("Not an isolated browser test task")
    return file_turn.ModelStep("local-fixed-sdk-test", "", "browser_sdk_call", {
        "path": "browser-sdk-proof.txt", "content": "local SDK receipt",
    })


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
