"""默认离线回放。使用 --online 启用向 DeepSeek 计费发送虚构资料的对话。"""
from __future__ import annotations

import argparse
import getpass
import socket
import sys
import threading
import time
import warnings
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "src")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", action="store_true", help="允许在发送消息时调用 DeepSeek")
    parser.add_argument("--env-file", type=Path, help="明确指定自己的模型配置，未指定时隐藏输入密钥")
    parser.add_argument("--port", type=int, default=8098)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    if not args.online:
        if args.env_file is not None:
            parser.error("未启用在线对话。离线回放无需密钥。")
        replay = HERE / "replay.html"
        print(f"离线回放，不调用模型。双击 {replay}")
        if args.browser:
            webbrowser.open(replay.as_uri())
        return
    if not 1024 <= args.port <= 65535:
        parser.error("端口必须在 1024 到 65535 之间")
    url = f"http://127.0.0.1:{args.port}/"
    with socket.socket() as sock:
        sock.settimeout(1)
        if sock.connect_ex(("127.0.0.1", args.port)) == 0:
            parser.error("端口已有服务。请使用 --port 8099 等空闲端口，避免误用别人的账号。")
    print("在线试用会把输入、近期问答、样本记录和当前草稿发给 DeepSeek。按量计费，只用虚构资料。")
    print("正在加载官方 openJiuwen，首次启动可能需要一分钟。", flush=True)
    import uvicorn

    from assurance_ledger.rail.model_config import DeepSeekSettings, ModelConfigError, load_deepseek_settings
    from release_dialogue.agent import check_sdk
    from release_dialogue.conversation import configured_speaker
    from release_dialogue.evidence import Sources
    from release_dialogue.planner import configured
    from release_dialogue.server import create_app

    Sources.load()
    check_sdk()
    if args.env_file is not None:
        if not args.env_file.is_file():
            parser.error("找不到指定的模型配置文件。")
        try:
            settings = load_deepseek_settings(args.env_file, environ={})
        except ModelConfigError as error:
            parser.error(str(error))
    else:
        if not sys.stdin.isatty():
            parser.error("请在交互终端中输入，或使用 --env-file 指定自己的配置。")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                key = getpass.getpass("粘贴你自己的 DeepSeek API Key，输入不会显示，回车继续。").strip()
            except (getpass.GetPassWarning, EOFError):
                parser.error("无法隐藏输入，请使用 --env-file 指定自己的配置。")
        if not key or not key.isascii() or any(ch.isspace() for ch in key):
            parser.error("密钥格式不正确，请检查后重试。")
        settings = DeepSeekSettings(api_key=key)
    app = create_app(configured(settings), settings.model, args.port, configured_speaker(settings))
    print(f"本机试用 {url}  ·  Ctrl+C 或闲置两小时停止", flush=True)
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False))

    def watch():
        while not server.started:
            time.sleep(0.2)
        if args.browser:
            webbrowser.open(url)
        while not server.should_exit:
            time.sleep(15)
            if time.monotonic() - app.state.last_activity > 7200:
                server.should_exit = True

    threading.Thread(target=watch, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
