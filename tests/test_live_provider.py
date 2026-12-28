"""Synthetic text, private temporary CLI and loopback HTTP only."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from galgame_assistant.models import AppSettings
from galgame_assistant.prompts import REPLY_ANALYSIS_SCHEMA
from galgame_assistant.providers import ProviderError, _live_worker, create_provider, live

PROMPT = '【当前消息/语境】\n"虚构聊天：今晚见吗？ $my-test @file"\n【回复要求】'
RESPONSE = {"mood": "开心", "danger_level": 111,
            "options": [{"reply": f"假回复{i}", "risk": "low"} for i in range(4)]}
CATALOG = '''
import json, sys, os
from pathlib import Path
args = sys.argv[1:]
if args == ["debug", "models", "--bundled"]:
    assert not sys.stdin.buffer.read()
    print(json.dumps({"models": [{"slug":"local","visibility":"list","priority":1,
            "use_responses_lite":True, "supported_reasoning_levels":[{"effort":"medium"}],
            "shell_type":"unified_exec", "tool_mode":"code_mode_only"}]}))
    sys.exit()
'''


def _peer_closed(client: socket.socket) -> bool:
    try:
        return client.recv(1) == b""
    except ConnectionResetError:
        return True  # Windows resets the socket when the owning process is terminated.


class ProviderTests(unittest.TestCase):
    def test_mock_uses_only_current_section_and_keeps_manual_demo(self):
        settings = AppSettings(provider="mock")
        manual = create_provider(settings)
        manual.delay_seconds = 0
        for text, danger in (("没事", 72), ("加班", 48), ("天气好", 22)):
            with self.subTest(text=text):
                prompt = f"【可选画像】生气【当前消息/语境】{text}【回复要求】"
                result = live.generate_live_replies(settings, prompt, threading.Event())
                self.assertEqual(result.danger_level, danger)
                self.assertEqual(len({o.reply for o in result.options if o.reply}), 4)
                self.assertTrue(all(o.risk != "high" and o.affection_delta > 0 for o in result.options))
                self.assertEqual(manual.generate_replies(prompt).options[-1].risk, "high")

    def test_preflight_and_precancel_never_start_a_process(self):
        with patch.object(live.subprocess, "Popen") as start:
            live.validate_live_provider(AppSettings(provider="openai_api", api_key="fake"))
            for kind in ("agy", "claude", "bogus", ""):
                with self.assertRaisesRegex(ProviderError, "Codex"):
                    live.generate_live_replies(AppSettings(provider=kind), PROMPT, threading.Event())
            for params in ({"api_key": ""}, {"api_key": "fake\nheader"}, {"api_model": ""},
                           {"api_base_url": "https://user:pw@example.org/v1"},
                           {"api_base_url": "http://example.org/v1"},
                           {"api_base_url": "https://[invalid"}, {"api_base_url": "file:///x"}):
                settings = replace(AppSettings(provider="openai_api", api_key="fake"), **params)
                with self.assertRaises(ProviderError):
                    live.validate_live_provider(settings)
            cancel = threading.Event()
            cancel.set()
            for kind in ("mock", "codex", "openai_api"):
                with self.assertRaisesRegex(ProviderError, "取消"):
                    live.generate_live_replies(AppSettings(provider=kind), PROMPT, cancel)
            start.assert_not_called()

    def test_error_classification_has_no_variable_text(self):
        unique = "req-FAKE-4321 fake-secret D:/private"
        cases = {
            "Please run codex login to authenticate": "login",
            "unexpected status 401 Unauthorized": "login",
            "unexpected status 403 Forbidden": "permission",
            "error loading config.toml: invalid type": "config",
            "error: unexpected argument '--unknown'": "config",
            "Unknown model 'private-alias'": "model",
            "model_not_found": "model",
            "Invalid schema for response_format": "schema",
            "Unsupported parameter: tool_choice": "parameter",
            "The input exceeds the context window": "context",
            "An error occurred while processing your request.": "service",
            '{"error":{"message":"unidentified server fault"}}': "service",
            "reasoning.effort must be one of medium, high": "effort",
            "Unsupported value: 'low' is not supported with the current model": "effort",
            "stream disconnected before completion: error sending request": "network",
            "connection timed out": "timeout",
            "exceeded retry limit, last status: 429 Too Many Requests": "rate_limit",
            "You've hit your usage limit": "rate_limit",
            "HTTP 502 Bad Gateway": "upstream",
            "unexpected status 404 Not Found": "http",
            "some other issue": "unknown",
        }
        for text, expected in cases.items():
            with self.subTest(expected=expected):
                category = _live_worker._classify(text + " " + unique)
                error = live.LiveProviderError(category)
                self.assertEqual(error.category, expected)
                self.assertNotIn(unique, str(error))
        self.assertEqual(live.LiveProviderError(unique).category, "unknown")
        self.assertNotIn(unique, str(live.LiveProviderError(unique)))
        safe = live.LiveProviderError(unique, unique, "http_503", "req_4321", "http_4321", "exec")
        self.assertEqual(safe.diagnostic, ("exec", "http_503"))

    def test_v1_final_answer_survives_shutdown_failure_only_after_completion(self):
        reply = json.dumps(RESPONSE)
        events = [
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": reply}},
        ]

        def result(last: str) -> bytes:
            stdout = "\n".join(json.dumps(event) for event in [*events, {"type": last}])
            return _live_worker._codex_result(subprocess.CompletedProcess(
                ["fake"], 1, stdout.encode(), b"synthetic shutdown error",
            ))

        self.assertEqual(result("turn.completed"), reply.encode())
        for state in ("turn.failed", "turn.interrupted"):
            with self.assertRaises(_live_worker._Failure):
                result(state)


class CodexTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.script = self.root / "fake codex.py"
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root), PROGRAMDATA=str(self.root)))
        self.cli = self.enterContext(patch.object(
            live, "resolve_cli_command", return_value=[sys._base_executable, "-I", str(self.script)],
        ))

    def test_preflight_allows_global_instructions_but_rejects_bad_model_and_missing_cli(self):
        with patch.object(live.subprocess, "Popen") as start:
            live.validate_live_provider(AppSettings())
            with self.assertRaises(ProviderError):
                live.validate_live_provider(AppSettings(model="--cloud"))
            (self.root / "AGENTS.md").write_text("fake private context", encoding="utf-8")
            live.validate_live_provider(AppSettings())
            self.cli.return_value = None
            with self.assertRaisesRegex(ProviderError, "codex.exe"):
                live.validate_live_provider(AppSettings())
            start.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows runtime file permissions")
    def test_runtime_marker_permission_fails_before_cli_and_frees_after_fix(self):
        marker = self.root / "installation_id"
        marker.write_text("synthetic marker", encoding="utf8")
        with patch.object(live.subprocess, "Popen") as launch:
            marker.chmod(0o444)
            try:
                for action in (lambda: live.validate_live_provider(AppSettings()),
                               lambda: live.generate_live_replies(AppSettings(), PROMPT, threading.Event())):
                    with self.assertRaises(live.LiveProviderError) as caught:
                        action()
                    self.assertEqual(caught.exception.category, "home_readonly")
                    self.assertNotIn(str(self.root), str(caught.exception))
                launch.assert_not_called()
            finally:
                marker.chmod(0o666)
            live.validate_live_provider(AppSettings())
        self.assertEqual(marker.read_text(), "synthetic marker")

    def test_preflight_never_claims_the_cli_runtime_file_for_writing(self):
        marker = self.root / "installation_id"
        marker.write_text("fixture")
        with patch.object(os, "open", side_effect=AssertionError("only codex.exe owns the file")):
            live.validate_live_provider(AppSettings())

    def test_config_stamp_checks_paths_and_file_identity_without_reading_contents(self):
        with patch.object(Path, "open", side_effect=AssertionError("must not read settings")):
            for provider in ("mock", "openai_api"):
                self.assertEqual(live.live_config_stamp(AppSettings(provider=provider)), ())
            self.cli.assert_not_called()
            original = live.live_config_stamp(AppSettings())
        config = self.root / "config.toml"
        config.write_text("fake-private-header")
        with patch.object(Path, "open", side_effect=AssertionError("must not read settings")):
            current = live.live_config_stamp(AppSettings())
            self.assertNotEqual(original, current)
            self.assertNotIn("fake-private-header", repr(current))
            self.assertEqual(live.live_config_stamp(AppSettings()), current)
        copy = self.root / "copy.toml"
        copy.write_text("fake-private-header")
        stamp = config.stat().st_mtime_ns
        os.utime(copy, ns=(stamp, stamp))
        copy.replace(config)
        replacement = live.live_config_stamp(AppSettings())
        self.assertNotEqual(current, replacement)
        self.cli.return_value = [str(self.root / "different.exe")]
        self.assertNotEqual(replacement, live.live_config_stamp(AppSettings()))
        if os.name == "nt":
            before = live.live_config_stamp(AppSettings())
            system = self.root / "OpenAI" / "Codex"
            system.mkdir(parents=True)
            (system / "config.toml").touch()
            self.assertNotEqual(before, live.live_config_stamp(AppSettings()))

    def test_stale_binding_blocks_worker_before_launch(self):
        settings = AppSettings()
        bound = live.live_config_stamp(settings)
        (self.root / "config.toml").write_text('model = "other"')
        with patch.object(live.subprocess, "Popen") as start:
            with self.assertRaises(live.LiveProviderError) as caught:
                live.generate_live_replies(settings, PROMPT, threading.Event(), expected_stamp=bound)
            self.assertEqual(caught.exception.category, "changed")
            start.assert_not_called()

    def test_bound_stamp_passes_the_checked_snapshot_to_worker(self):
        settings = AppSettings()
        bound = live.live_config_stamp(settings)
        checked = tuple(list(bound))
        with patch.object(_live_worker, "codex_stamp", return_value=checked) as snapshot:
            with patch.object(live, "_run_codex", return_value=json.dumps(RESPONSE).encode()) as worker:
                live.generate_live_replies(settings, PROMPT, threading.Event(), expected_stamp=bound)
            snapshot.assert_called_once_with(self.cli.return_value[0])
            self.assertIs(worker.call_args.args[0]["stamp"], checked)

    def test_profile_change_while_preparing_request_blocks_exec(self):
        config = self.root / "config.toml"
        self.script.write_text(
            f"from pathlib import Path; Path({str(config)!r}).write_text('model = \"other\"')\n"
            + CATALOG + f"Path({str(self.root / 'called')!r}).touch()", encoding="utf-8",
        )
        settings = AppSettings()
        with self.assertRaises(live.LiveProviderError) as caught:
            live.generate_live_replies(settings, PROMPT, threading.Event(),
                                       expected_stamp=live.live_config_stamp(settings))
        self.assertEqual(caught.exception.category, "changed")
        self.assertFalse((self.root / "called").exists())

    def test_codex_stdin_isolated_text_only_and_default_model(self):
        self.script.write_text(CATALOG + r'''
assert args[0] == "exec" and args[-1] == "-"
assert "--json" in args and "--strict-config" not in args
assert "--ignore-user-config" not in args and "--ephemeral" in args
assert "--no-subagents" in args and "--no-read-memories" in args
assert "-i" not in args and "-o" not in args and "--image" not in args
assert args[args.index("--web-search")+1] == "disabled"
assert args[args.index("-s")+1] == "read-only"
assert args[args.index("--effort")+1] == "medium"
disabled = {args[i+1] for i,s in enumerate(args) if s == "--disable"}
assert {"shell_tool","view_image","multi_agent_v2","code_mode_host","apps","plugins","hooks"} <= disabled
assert {"include_environment_context=false","notify=[]","project_doc_max_bytes=0"} <= set(args)
assert {"mcp_servers.fake-one.enabled=false","mcp_servers.other.enabled=false"} <= set(args)
assert "fake-private-header" not in str(args)
assert "虚构聊天" not in str(args) and "虚构聊天" not in str(os.environ)
prompt = sys.stdin.buffer.read().decode()
assert "虚构聊天" in prompt and "$my-test" not in prompt and r"\u0024my-test" in prompt
assert Path.cwd().name.startswith("gallove_live_")
for var in ("TEMP", "TMP", "TMPDIR"):
    assert Path(os.environ[var]) == Path.cwd() / "tmp" and Path(os.environ[var]).is_dir()
for key, directory in (("log_dir", "logs"), ("sqlite_home", "state")):
    subdir = Path.cwd() / directory
    assert subdir.is_dir() and f'{key}="{subdir.as_posix()}"' in args
opts = json.loads(Path("schema.json").read_text())["properties"]["options"]
assert opts["items"]["properties"]["risk"]["enum"] == ["low", "medium"]
model = json.loads(Path("model.json").read_text())["models"][0]
assert model["shell_type"] == "disabled" and model["input_modalities"] == ["text"]
assert model["slug"] == "local" and model["tool_mode"] == "direct"
assert model["use_responses_lite"] and model["supported_reasoning_levels"] == [{"effort":"medium"}]
selected = args[args.index("-m")+1] if "-m" in args else "cli-decides"
''' + f'\nreply=json.dumps(dict({RESPONSE!r}, subtext=selected, mood=str(Path.cwd())))\n'
      'print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":reply}}))',
                               encoding="utf-8")
        config = self.root / "config.toml"
        servers = ('[mcp_servers]\n[mcp_servers.fake-one]\nurl="http://127.0.0.1:1"\n'
                   '[mcp_servers."other"]\ncommand="fake"\n'
                   '[mcp_servers."other".env]\nX="fake-private-header"\n')
        for model, preset in (("", ""), ("", "chosen-model"), ("my-model", "chosen-model")):
            config.write_text((f'model="{preset}"\n' if preset else "") + servers)
            settings = AppSettings(model=model, effort="medium")
            result = live.generate_live_replies(settings, PROMPT, threading.Event())
            self.assertEqual(result.subtext, model or "cli-decides")
            self.assertFalse(Path(result.mood).exists())
            self.assertEqual(result.options[-1].reply, "假回复3")
        risk = REPLY_ANALYSIS_SCHEMA["properties"]["options"]["items"]["properties"]["risk"]
        self.assertIn("high", risk["enum"])

    def test_unsupported_inline_mcp_config_stops_before_launch(self):
        (self.root / "config.toml").write_text('mcp_servers = { test = { command = "fake" } }')
        self.script.write_text(f"from pathlib import Path; Path({str(self.root / 'called')!r}).touch()",
                               encoding="utf-8")
        with self.assertRaises(ProviderError):
            live.generate_live_replies(AppSettings(model="fake"), PROMPT, threading.Event())
        self.assertFalse((self.root / "called").exists())

    def test_workspace_failure_does_not_launch_or_fall_back_to_user_home(self):
        original = live._run_worker

        def block_state(request, cancel, cwd):
            (Path(cwd) / "state").touch()
            return original(request, cancel, cwd)

        with patch.object(live, "_run_worker", block_state), self.assertRaises(live.LiveProviderError) as error:
            live.generate_live_replies(AppSettings(), PROMPT, threading.Event())
        self.assertEqual(error.exception.category, "workspace")
        self.assertEqual(error.exception.diagnostic, ("cli", "workspace"))

    def test_codex_storage_denials_are_distinct_from_temp_setup(self):
        for number, tag in ((5, "access_denied"), (32, "file_locked")):
            self.script.write_text(CATALOG + f'''
print("private-fake-path: os error {number}", file=sys.stderr)
sys.exit(1)
''')
            with self.assertRaises(live.LiveProviderError) as error:
                live.generate_live_replies(AppSettings(), PROMPT, threading.Event())
            self.assertEqual(error.exception.category, "home_locked" if number == 32 else "storage")
            self.assertIn(tag, error.exception.diagnostic)
            self.assertNotIn("private-fake-path", str(error.exception))

    def test_no_raw_cli_diagnostic_or_fallback(self):
        for code in (0, 1):
            self.script.write_text(
                CATALOG + f"print('fake-secret')\nprint('fake-secret', file=sys.stderr)\nsys.exit({code})"
            )
            with self.assertRaises(live.LiveProviderError) as caught:
                live.generate_live_replies(AppSettings(model="fake"), PROMPT, threading.Event())
            self.assertEqual(caught.exception.category, "unknown" if code else "output")
            self.assertNotIn("fake-secret", str(caught.exception))

    def test_structured_cli_failure_ignores_warnings_and_redacts_ids(self):
        self.script.write_text(CATALOG + '''
print(json.dumps({"type":"thread.started","thread_id":"thread-SECRET"}))
print(json.dumps({"type":"turn.started"}))
print(json.dumps({"type":"item.completed","item":{"type":"error","severity":"warning","message":"config.toml"}}))
print(json.dumps({"type":"error","message":"unexpected status 503: req-FAKE-4321 fake-secret"}))
print(json.dumps({"type":"turn.failed","error":{"message":"turn failed"}}))
sys.exit(1)
''')
        with self.assertRaises(live.LiveProviderError) as caught:
            live.generate_live_replies(AppSettings(), PROMPT, threading.Event())
        self.assertEqual(caught.exception.category, "upstream")
        self.assertNotIn("req-FAKE", str(caught.exception))
        self.assertNotIn("fake-secret", str(caught.exception))
        self.assertEqual(set(caught.exception.diagnostic), {
            "cli", "exec", "exit_1", "thread_started", "turn_started",
            "error_event", "turn_failed", "warning", "http_503",
        })

    def test_unrecognized_failure_reports_structure_but_not_cli_text(self):
        self.script.write_text(CATALOG + '''
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"API KEY 401"}}))
print(json.dumps({"type":"turn.failed","error":{"message":"ref-30123"}}))
print("fake-secret",file=sys.stderr)
sys.exit(1)
''')
        with self.assertRaises(live.LiveProviderError) as caught:
            live.generate_live_replies(AppSettings(), PROMPT, threading.Event())
        self.assertEqual(caught.exception.category, "unknown")
        self.assertEqual(set(caught.exception.diagnostic), {
            "cli", "exec", "exit_1", "assistant_message", "turn_failed", "stderr",
        })

    def test_timeout_reaps_a_blocked_cli(self):
        self.script.write_text(CATALOG + "import time; time.sleep(5)")
        with patch.object(live, "_TIMEOUT", 0.25), self.assertRaisesRegex(ProviderError, "超时"):
            live.generate_live_replies(AppSettings(model="fake"), PROMPT, threading.Event())

    def test_cancel_waits_for_windows_to_release_temporary_state(self):
        locked = PermissionError()
        locked.winerror = 32
        with patch.object(live.tempfile, "TemporaryDirectory") as temporary:
            workspace = temporary.return_value
            workspace.cleanup.side_effect = [locked, None]
            with patch.object(live, "_run_worker", side_effect=ProviderError("已取消生成。")):
                with self.assertRaisesRegex(ProviderError, "取消"):
                    live.generate_live_replies(AppSettings(model="fake"), PROMPT, threading.Event())
            self.assertEqual(workspace.cleanup.call_count, 2)

    def test_cancel_closes_cli_grandchild_socket(self):
        listener = self.enterContext(socket.socket())
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(4)
        # The socket is owned by a grandchild, not by the CLI or the worker.
        child = (f"import socket,time;f=open('held.tmp','wb');s=socket.create_connection({listener.getsockname()!r});"
                 "s.sendall(b'R');time.sleep(6)")
        self.script.write_text(
            CATALOG + f"import subprocess,sys\nsubprocess.run([sys.executable,'-I','-c',{child!r}])"
        )
        cancel = threading.Event()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(live.generate_live_replies, AppSettings(model="fake"), PROMPT, cancel)
            try:
                client, _ = listener.accept()
                self.enterContext(client)
                client.settimeout(1)
                self.assertEqual(client.recv(1), b"R")
            finally:
                cancel.set()
            with self.assertRaisesRegex(ProviderError, "取消"):
                future.result(timeout=1.5)
            self.assertTrue(_peer_closed(client))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.received = []
        self.started = threading.Event()
        self.disconnected = threading.Event()
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.received.append((self.path, self.headers["Authorization"], body))
                test.started.set()
                if self.path.startswith("/wait/"):
                    self.connection.settimeout(4)
                    if _peer_closed(self.connection):
                        test.disconnected.set()
                    return
                if self.path.startswith("/redirect/"):
                    self.send_response(302)
                    self.send_header("Location", "/should-not-visit")
                    self.end_headers()
                    return
                if self.path.startswith("/error/"):
                    self.send_error(int(self.path.split("/")[2]), "fake-secret")
                    return
                self.send_response(200)
                self.end_headers()
                msg = {"content": json.dumps(RESPONSE)}
                if self.path.startswith("/tool/"):
                    msg["tool_calls"] = [{"name": "unexpected"}]
                self.wfile.write(json.dumps({"choices": [{"message": msg}]}).encode())

            def do_GET(self):
                test.received.append(self.path)
                self.send_error(400)

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.settings = AppSettings(provider="openai_api", api_base_url=self.base + "/v1/",
                                    api_model="fake-model", api_key="fake-secret")

    def test_api_text_only_and_existing_parser(self):
        result = live.generate_live_replies(self.settings, PROMPT, threading.Event())
        self.assertEqual((result.danger_level, result.options[0].reply), (100, "假回复0"))
        (path, auth, body), = self.received
        self.assertEqual((path, auth, body["model"]), ("/v1/chat/completions", "Bearer fake-secret", "fake-model"))
        self.assertNotIn("tools", body)
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertTrue(body["messages"][1]["content"].startswith(PROMPT))
        self.assertNotIn("fake-secret", str(body))

    def test_api_errors_redirects_and_tool_calls_do_not_leak_or_retry(self):
        cases = {"/error/401": "api_auth", "/error/403": "permission", "/error/429": "rate_limit",
                 "/error/502": "upstream", "/redirect": "http", "/tool": "output"}
        for prefix, expected in cases.items():
            with self.assertRaises(live.LiveProviderError) as caught:
                live.generate_live_replies(replace(self.settings, api_base_url=self.base + prefix),
                                           PROMPT, threading.Event())
            self.assertNotIn("fake-secret", str(caught.exception))
            self.assertEqual(caught.exception.category, expected)
        self.assertEqual(len(self.received), len(cases))

    def test_cancel_interrupts_pending_response(self):
        cancel = threading.Event()
        settings = replace(self.settings, api_base_url=self.base + "/wait")
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(live.generate_live_replies, settings, PROMPT, cancel)
            try:
                self.assertTrue(self.started.wait(3))
            finally:
                cancel.set()
            with self.assertRaisesRegex(ProviderError, "取消"):
                future.result(timeout=1.5)
            self.assertTrue(self.disconnected.wait(1))
