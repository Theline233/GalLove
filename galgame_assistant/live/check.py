"""One synthetic incoming turn. No WeChat reader, clipboard, account data or profile."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep

from PySide6.QtCore import QIODevice, QSaveFile

from ..models import AppSettings
from ..prompts import build_live_prompt
from ..providers.base import resolve_cli_command
from ..providers.live import LiveProviderError, generate_live_replies, live_config_stamp, validate_live_provider
from .session import LiveView, ReplyFlow
from .types import ChatLine


SAMPLE = "周末要不要一起去看展"


class EngineCheck:
    """Drive the production conversation state machine without a live contact."""

    def __init__(self, settings: AppSettings, stamp: tuple):
        self.started = monotonic()
        self.flow = ReplyFlow(lambda turn, cancel: generate_live_replies(
            settings, build_live_prompt(turn), cancel, expected_stamp=stamp,
        ))
        self.incoming = (ChatLine("her", SAMPLE),)
        self.view = self.flow.observe((), "sample", self.started)

    def advance(self) -> LiveView:
        self.view = self.flow.observe(self.incoming, "sample", monotonic())
        return self.view

    def stop(self) -> None:
        self.flow.stop()


def save_check(path: Path, settings: AppSettings, view: LiveView, elapsed: float) -> bool:
    """Only these fixed metrics leave the check. No body, account, key, or URL."""
    options = view.result.options if view.result else []
    stat = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider": settings.provider,
        "status": view.phase,
        "elapsed_ms": round(elapsed * 1000),
        "distinct_replies": len({"".join(o.reply.split()) for o in options}),
        "diagnostic": view.diagnostic,
    }
    data = json.dumps(stat, ensure_ascii=False, indent=2).encode("utf8")
    file = QSaveFile(str(path))
    return file.open(QIODevice.OpenModeFlag.WriteOnly) and file.write(data) == len(data) and file.commit()


def confirm_console() -> bool:
    """Keep all localized strings out of cmd.exe's code-page-dependent parser."""
    print("GalLove · 本机 Codex 自动回复自检")
    print(f"只测试一次虚构消息「{SAMPLE}」，可能消耗少量额度。")
    print("不读取微信、截图、画像或应用数据库。")
    print("按 Y 测试一次，按 N 取消：", end="", flush=True)
    if os.name == "nt" and sys.stdin.isatty():
        import msvcrt

        pressed = msvcrt.getwch().lower()
        print("Y" if pressed == "y" else "已取消")
        return pressed == "y"
    return sys.stdin.readline().strip().lower() == "y"


def check_codex_once(report: Path) -> int:
    """Console entry point for troubleshooting when a dialog or startup fails."""
    settings = AppSettings(provider="codex", auto_paste=False, dock_to_wechat=False)
    start = monotonic()
    report.parent.mkdir(parents=True, exist_ok=True)
    save_check(report, settings, LiveView("checking", ""), 0)
    check = None
    try:
        validate_live_provider(settings)
        stamp = live_config_stamp(settings)
        cli = resolve_cli_command("codex")
        if not cli:
            raise LiveProviderError("cli_missing")
        login = subprocess.run(
            [*cli, "login", "status"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=12,
        )
        if login.returncode:
            raise LiveProviderError("login")
        print("已确认本机登录，正在模拟新来信…")
        check = EngineCheck(settings, stamp)
        previous = ""
        while True:
            view = check.advance()
            if view.phase in ("result", "error", "lost"):
                break
            if view.phase != previous:
                previous = view.phase
                save_check(report, settings, view, monotonic() - start)
                print(view.detail)
            sleep(0.1)
    except LiveProviderError as exc:
        view = LiveView("preflight", str(exc), diagnostic=(exc.category, *exc.diagnostic))
    except (OSError, subprocess.SubprocessError):
        view = LiveView("preflight", "无法启动本机 Codex CLI", diagnostic=("startup",))
    except KeyboardInterrupt:
        view = LiveView("cancelled", "测试已停止")
    finally:
        if check:
            check.stop()
    elapsed = monotonic() - start
    if not save_check(report, settings, view, elapsed):
        print("无法保存自检摘要，请以本窗口结果为准。")
    print(f"{view.detail}  ·  {elapsed:.1f} 秒")
    if view.result is not None:
        for i, option in enumerate(view.result.options, 1):
            line = "".join(c for c in option.reply if c.isprintable())
            print(f"{i}. {line[:140]}")
        return 0
    if view.diagnostic:
        print("诊断：" + " / ".join(view.diagnostic))
    return 1
