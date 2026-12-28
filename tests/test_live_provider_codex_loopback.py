"""Opt-in Windows test: python -B -m tests.test_live_provider_codex_loopback -v

Uses the installed codex.exe, a fresh synthetic home and an in-process HTTP fixture.
Ordinary unittest discovery never launches the installed CLI.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
import venv
from contextlib import chdir
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from galgame_assistant.models import AppSettings
from galgame_assistant.providers import live


@unittest.skipUnless(__name__ == "__main__" and os.name == "nt", "仅按模块显式运行本机回环测试")
class InstalledCodexLoopbackTests(unittest.TestCase):
    def setUp(self):
        binary = shutil.which("codex.exe")
        self.assertIsNotNone(binary, "找不到本机 codex.exe")
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gallove_fixture_")))
        self.home = root / "synthetic-home"
        self.temp = root / "中文 路径" / "build-temp"
        self.home.mkdir()
        self.temp.mkdir(parents=True)
        # A file where a directory would be required simulates unusable configured
        # storage without touching any ACL, existing log, user configuration or key.
        blocked = root / "not-a-directory"
        blocked.touch()
        self.calls = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reject(self):
                test.calls.append("unexpected endpoint")
                self.send_error(403)

            do_CONNECT = do_GET = reject

            def do_POST(self):
                if self.path != "/fixture/v1/responses":
                    self.reject()
                    return
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                body = json.loads(raw)
                tools = list(body.get("tools", []))
                for item in body["input"]:
                    if item.get("type") == "additional_tools":
                        tools.extend(item["tools"])
                # 0.180 advertises one Plan-only question tool even in Default mode.
                safe = all(t.get("name") == "message_user" and
                           all(s.get("name") == "request_user_input" for s in t.get("tools", []))
                           for t in tools)
                test.calls.append(("Authorization" in self.headers, safe, b"fake-turn" in raw,
                                   b"<environment_context>" not in raw))
                reply = {"options": [{"reply": f"虚构选项{i}"} for i in range(4)]}
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                events = [
                    {"type": "response.created", "response": {"id": "fixture", "status": "in_progress"}},
                    {"type": "response.output_item.done", "item": {
                        "type": "message", "role": "assistant", "id": "fixture-message",
                        "content": [{"type": "output_text", "text": json.dumps(reply)}],
                    }},
                    {"type": "response.completed", "response": {
                        "id": "fixture", "status": "completed",
                        "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                    }},
                ]
                for event in events:
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        (self.home / "config.toml").write_text(f'''
model_provider = "gallove_fixture"
chatgpt_base_url = "{base}/no-account"
check_for_update_on_startup = false
sqlite_home = "{blocked.as_posix()}/db"
log_dir = "{blocked.as_posix()}/logs"
[model_providers.gallove_fixture]
name = "Offline fixture"
base_url = "{base}/fixture/v1"
requires_openai_auth = true
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
[mcp_servers.synthetic]
url = "{base}/no-mcp"
[features]
api_key_model_discovery = false
statsig_gates = false
multi_agent_v2 = true
''', encoding="utf-8")
        # Do not inherit real credentials, proxy settings or user profile paths.
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMFILES")
               if k in os.environ}
        env.update(
            PATH=os.pathsep.join((str(Path(binary).parent), str(Path(env["SYSTEMROOT"]) / "System32"))),
            HOME=str(root), USERPROFILE=str(root), APPDATA=str(root), LOCALAPPDATA=str(root),
            PROGRAMDATA=str(root), CODEX_HOME=str(self.home), CODEX_API_KEY=uuid.uuid4().hex,
            TMP=str(self.temp), TEMP=str(self.temp), TMPDIR=str(self.temp),
            OPENAI_BASE_URL=base + "/no-fallback", HTTP_PROXY=base, HTTPS_PROXY=base, ALL_PROXY=base,
            NO_PROXY="127.0.0.1,localhost", RUST_LOG="off",
        )
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.enterContext(patch.object(tempfile, "tempdir", str(self.temp)))
        self.enterContext(patch.object(live, "_TIMEOUT", 20))

    def generate(self):
        settings = AppSettings(provider="codex", effort="low")
        return live.generate_live_replies(
            settings, '【当前消息/语境】\n"虚构消息 fake-turn"', threading.Event(),
            expected_stamp=live.live_config_stamp(settings),
        )

    def test_disposable_storage_with_chinese_temp_path(self):
        result = self.generate()
        self.assertEqual([o.reply for o in result.options], [f"虚构选项{i}" for i in range(4)])
        self.assertEqual(self.calls, [(True, True, True, True)])
        self.assertFalse(any(self.temp.glob("gallove_live_*")))

    def test_v1_and_live_need_the_same_runtime_file(self):
        from galgame_assistant.providers import ProviderError
        from galgame_assistant.providers.codex_cli import CodexCLIProvider

        # Compare the old command and the new one against the same endpoint.
        # Only count model requests: the legacy client also performs discovery.
        config = self.home / "config.toml"
        common = config.read_text(encoding="utf-8").split("[mcp_servers.synthetic]")[0]
        common = "\n".join(s for s in common.splitlines() if not s.startswith(("log_dir", "sqlite_home")))
        config.write_text(common + "\n[features]\napi_key_model_discovery=false\nstatsig_gates=false\n",
                          encoding="utf-8")
        marker = self.home / "installation_id"
        v1 = CodexCLIProvider(timeout=18)
        with chdir(self.temp):
            for blocked in (False, True):
                if blocked:
                    marker.chmod(0o444)
                try:
                    for generate in (lambda: v1.generate_replies("fake-turn"), self.generate):
                        self.calls.clear()
                        if blocked:
                            with self.assertRaises(ProviderError):
                                generate()
                        else:
                            self.assertEqual(len(generate().options), 4)
                        model_calls = [call for call in self.calls if isinstance(call, tuple)]
                        self.assertEqual(len(model_calls), int(not blocked))
                finally:
                    if blocked:
                        marker.chmod(0o666)

    def test_settings_dispatches_a_single_sample_and_only_reports_metrics(self):
        from PySide6.QtWidgets import QApplication
        from galgame_assistant.ui.settings_dialog import SettingsDialog

        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        report = self.temp / "live-check.json"
        dialog = SettingsDialog(AppSettings(provider="codex"), report_path=report)
        self.addCleanup(dialog.close)
        with patch.object(dialog, "_confirm_test", return_value=True):
            dialog.test_btn.click()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(dialog.preview.toPlainText().splitlines()), 4)
        summary = report.read_text(encoding="utf8")
        self.assertNotIn("虚构选项", summary)
        self.assertNotIn("看展", summary)
        result = json.loads(summary)
        self.assertEqual((result["status"], result["distinct_replies"]), ("result", 4))

    def test_one_shot_diagnostic_uses_the_same_live_flow(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from galgame_assistant.live.check import check_codex_once

        report = self.temp / "codex-check.json"
        # This fixture has only a dummy environment credential, never a
        # persisted user login. Stub login status, not generation or the CLI.
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as status:
            with redirect_stdout(StringIO()) as console:
                code = check_codex_once(report)
        self.assertEqual(code, 0)
        status.assert_called_once()
        self.assertEqual(status.call_args.args[0][-2:], ["login", "status"])
        self.assertEqual(len(self.calls), 1)
        self.assertIn("虚构选项3", console.getvalue())
        self.assertEqual(json.loads(report.read_text(encoding="utf8"))["distinct_replies"], 4)
        self.assertNotIn("虚构选项", report.read_text(encoding="utf8"))

    def test_windows_batch_launch_from_chinese_path(self):
        project = Path(__file__).resolve().parents[1]
        root = self.temp / "程序 诊断"
        root.mkdir()
        for name in ("check-codex.bat", "run.py"):
            shutil.copyfile(project / name, root / name)
        (root / "check-codex.bat").read_text(encoding="ascii")
        venv.EnvBuilder(with_pip=False).create(root / ".venv")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join((
            str(project), str(Path(sys.prefix) / "Lib" / "site-packages"),
        )))
        report = root / "data" / "codex-check.json"
        for key in (b"N", b"Y"):
            run = subprocess.run(
                [env["COMSPEC"], "/d", "/c", "check-codex.bat"], cwd=root, env=env,
                input=key + b"\r\n\r\n", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.assertIn("本机 Codex 自动回复自检".encode(), run.stdout)
            if key == b"N":
                self.assertEqual(run.returncode, 0)
                self.assertFalse(report.exists())
            else:
                # No saved ChatGPT account exists in the loopback fixture.
                self.assertEqual(json.loads(report.read_text(encoding="utf8"))["diagnostic"], ["login"])

    def test_live_conversation_dispatches_one_turn_to_installed_cli(self):
        from galgame_assistant.live import session
        from galgame_assistant.live.types import ChatLine
        from galgame_assistant.live.windows import ChatTarget

        reader = Mock(source="OCR")
        reader.read.return_value = (ChatLine("me", "之前的消息"),)
        self.enterContext(patch.object(session, "WindowReader", return_value=reader))
        self.enterContext(patch.object(session, "validate_target", return_value=object()))
        self.enterContext(patch.object(session, "is_background_only", return_value=False))
        settings = AppSettings(provider="codex", auto_paste=False)
        target = ChatTarget(455, 10, "虚构窗口", "ChatWnd", 90)
        binding = session.Binding(target, route=live.live_config_stamp(settings))
        storage = Mock()
        watch = session.LiveSession(binding, settings, storage)
        watch.interval = 0.1
        watch.flow.stream.quiet_seconds = 0.2

        def wait_for(phase):
            end = time.monotonic() + 24
            while time.monotonic() < end:
                if watch.view.phase == phase:
                    return
                if watch.view.phase in ("lost", "error", "blocked"):
                    break
                time.sleep(0.03)
            self.fail(f"Expected {phase}, got {watch.view!r}")

        watch.start()
        try:
            wait_for("watching")
            self.assertFalse(self.calls)
            reader.read.return_value += (ChatLine("her", "fake-turn"), ChatLine("her", "一起去看展吗"))
            wait_for("result")
            result = watch.view.result
            self.assertEqual(result.detected_her_message, "fake-turn\n一起去看展吗")
            self.assertEqual([o.reply for o in result.options], [f"虚构选项{i}" for i in range(4)])
            self.assertTrue(watch.is_current(result))
            reader.read.return_value += (ChatLine("me", "我先看看日程"),)
            wait_for("watching")
            self.assertFalse(watch.is_current(result))
        finally:
            watch.stop()
            watch.join(4)
        self.assertFalse(watch.is_alive())
        self.assertEqual(self.calls, [(True, True, True, True)])
        self.assertFalse(storage.mock_calls)
        self.assertFalse(any(self.temp.glob("gallove_live_*")))

    def test_unusable_installation_marker_stops_before_request(self):
        # Simulate permission loss *after* preflight, so we keep exercising
        # the real CLI's startup failure in addition to the early write check.
        def lost_access():
            (self.home / "installation_id").mkdir()

        with patch.object(live, "_check_codex_runtime", side_effect=lost_access):
            with self.assertRaises(live.LiveProviderError) as caught:
                self.generate()
        self.assertEqual(caught.exception.category, "init_denied")
        self.assertTrue({"exec", "exit_1", "no_stdout", "storage"} <= set(caught.exception.diagnostic))
        self.assertEqual(self.calls, [])
        self.assertFalse(any(self.temp.glob("gallove_live_*")))


if __name__ == "__main__":
    unittest.main()
