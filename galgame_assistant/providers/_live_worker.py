"""One isolated, interruptible request. Only stdin/stdout carry private text.

Invoked with Python -I -S. Do not import the application, site packages or storage.
"""
from __future__ import annotations

import json
import mmap
import os
import re
import subprocess
import sys
from pathlib import Path

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Diagnostics are fixed flags, never excerpts or arbitrary event names, numbers or IDs.
_EVENTS = {
    "thread.started": "thread_started", "turn.started": "turn_started",
    "turn.completed": "turn_completed", "turn.failed": "turn_failed", "error": "error_event",
}
_MARKERS = {
    "service_json": r'^\s*\{\s*"(?:error|detail)"\s*:',
    "schema": r"schema|response_format|text\.format",
    "tool": r"\btools?\b|tool_choice|function_call|code.mode|mcp",
    "model": r"\bmodel\b|model_not_found",
    "effort": r"\beffort\b|reasoning",
    "auth": r"auth|token expired|account|credentials?|login",
    "config": r"config\.toml|configuration|feature flag|model_catalog",
    "storage": r"file|directory|sqlite|database|os error|permission denied",
    "access_denied": r"os error 5\b|permission denied|access is denied|read-only file system",
    "file_locked": r"os error (?:32|33)\b|sharing violation|database is locked",
    "state_io": r"sqlite|database|log_dir|sqlite_home",
    "home_io": r"installation_id|codex_home",
    "cli_init": r"failed to initialize (?:in-process )?app.server|initializ.{0,30}app.server client",
    "sandbox": r"sandbox|job object|access is denied",
    "websocket": r"websocket|\bwss?://",
    "stream": r"\bstream|event.stream|\bsse\b",
    "transport": r"connect|tls|certificate|proxy|network|dns",
    "retry": r"retry|reconnect|attempts? exhausted",
    "gateway": r"gateway|upstream|server error|overloaded|temporarily unavailable",
    "parameter": r"unsupported|invalid (?:value|request)|parameter|argument|unexpected field",
    "panic": r"panicked|fatal runtime error|stack overflow",
}
_HTTP_STATUS = re.compile(r"\b(?:status(?:[ _]code)?|http(?:/\d(?:\.\d)?)?)[: =]+([45]\d\d)\b")
_HTTP_FLAGS = {f"http_{status}" for status in (400, 401, 403, 404, 408, 413, 422, 429, 500, 502, 503, 504)}
DIAGNOSTIC_FLAGS = frozenset(_EVENTS.values()) | _MARKERS.keys() | _HTTP_FLAGS | {
    "input", "job", "catalog", "cli", "api", "exec", "parse", "worker", "worker_crash",
    "exit_ok", "exit_1", "exit_2", "exit_other", "stderr", "non_json", "warning",
    "assistant_message", "error_item", "before_exec", "unknown_event", "no_stdout", "workspace",
}


class _Failure(Exception):
    """Only fixed codes cross the private worker pipe on failure."""


def _classify(detail: str, status: int | None = None) -> str:
    """Map CLI diagnostics or a rejected API request to fixed error codes."""
    text = detail.casefold()
    if status is None:
        match = _HTTP_STATUS.search(text)
        if match:
            status = int(match[1])
    if status == 401:
        return "login"
    if status == 403:
        return "permission"
    if status == 429:
        return "rate_limit"
    if status and status >= 500:
        return "upstream"
    if re.search(r"invalid (?:json )?schema|response_format|output.schema|text\.format|structured output", text):
        return "schema"
    if re.search(r"reasoning[._ ](?:effort|level)|unsupported effort|"
                 r"""unsupported value:\s*['"]?(low|medium|high)\b|思考强度|推理强度""", text):
        return "effort"
    if re.search(r"model_not_found|unknown model|unsupported model|model .{0,120}"
                 r"(?:not (?:supported|available|found|exist|allowed)|unavailable|does not exist)", text):
        return "model"
    if re.search(r"rate[ _-]?limit|too many requests|usage limit|quota|限流|额度不足", text):
        return "rate_limit"
    if re.search(r"unauthorized|authentication failed|invalid[ _]api[ _]key|"
                 r"not logged in|sign in|log in|login required|codex login|refresh[ _]token|"
                 r"token (?:has )?expired|invalid[_ ]token|authentication required|请重新登录", text):
        return "login"
    if re.search(r"context_length_exceeded|context window|maximum context|input is too long", text):
        return "context"
    if re.search(r"unsupported parameter|unknown parameter|unrecognized request argument|"
                 r"unsupported field|instructions are required|invalid tool|tool_choice", text):
        return "parameter"
    if re.search(r"server_error|internal server error|error (?:occurred )?(?:while )?processing your request|"
                 r"overloaded|temporarily unavailable|high demand|bad gateway|upstream error", text):
        return "service"
    if status == 408 or re.search(r"timed? ?out|deadline has elapsed|连接超时", text):
        return "timeout"
    if status or re.search(r"unexpected status|invalid_request_error|bad request", text):
        return "http"
    if re.search(r"error sending request|connection (?:refused|reset|closed)|stream disconnected|"
                 r"failed to connect|network|dns|certificate|tls|proxy|websocket|网络错误", text):
        return "network"
    if re.search(r"config\.toml|loading config|parse config|invalid config|invalid value|"
                 r"unknown (?:feature|field|option)|unrecognized|unexpected argument|"
                 r"missing environment variable|model_catalog_json", text):
        return "config"
    if re.search(r"os error|failed to (?:open|write|read|remove)|database is locked|access is denied", text):
        return "startup"
    # Codex sometimes passes through an error envelope but strips its HTTP status.
    if re.match(_MARKERS["service_json"], text):
        return "service"
    return "unknown"


def _join_private_job() -> None:
    """Join before launching *anything*, including a CLI wrapper's first child."""
    import ctypes as c
    from ctypes.wintypes import DWORD, HANDLE

    class BasicLimits(c.Structure):
        _fields_ = [
            ("times", c.c_int64 * 2), ("flags", DWORD), ("working_set", c.c_size_t * 2),
            ("active_processes", DWORD), ("affinity", c.c_size_t), ("classes", DWORD * 2),
        ]

    class ExtendedLimits(c.Structure):
        _fields_ = [("basic", BasicLimits), ("io", c.c_uint64 * 6), ("memory", c.c_size_t * 4)]

    kernel = c.WinDLL("kernel32")
    kernel.CreateJobObjectW.restype = HANDLE
    kernel.SetInformationJobObject.argtypes = (HANDLE, c.c_int, c.c_void_p, DWORD)
    kernel.AssignProcessToJobObject.argtypes = (HANDLE, HANDLE)
    job = kernel.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)):
        raise OSError
    if not kernel.AssignProcessToJobObject(job, HANDLE(-1)):  # GetCurrentProcess()
        raise OSError
    # This unnamed handle is non-inheritable and is closed by Windows on process exit.


def _api(request: dict) -> bytes:
    import http.client
    import urllib.error
    import urllib.request
    from urllib.parse import urlsplit

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    schema = json.dumps(request["schema"], ensure_ascii=False)
    body = {
        "model": request["model"],
        "messages": [
            {"role": "system", "content": request["system"]},
            {"role": "user", "content": request["prompt"] + "\nJSON Schema:\n" + schema},
        ],
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        request["url"], data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + request["key"]},
    )
    handlers = [NoRedirect()]
    if urlsplit(req.full_url).hostname in ("localhost", "127.0.0.1", "::1"):
        handlers.append(urllib.request.ProxyHandler({}))
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=55) as resp:
            message = json.loads(resp.read(1024 * 1024))["choices"][0]["message"]
        if message.get("tool_calls") or message.get("function_call"):
            raise _Failure("output")
        return message["content"].encode("utf-8")
    except urllib.error.HTTPError as exc:
        with exc:
            detail = exc.read(8192).decode("utf-8", "replace") if exc.code in (400, 404, 422) else ""
        code = _classify(detail, exc.code)
        raise _Failure("api_auth" if code == "login" else code) from None
    except (OSError, http.client.HTTPException) as exc:
        timeout = isinstance(getattr(exc, "reason", exc), TimeoutError)
        raise _Failure("timeout" if timeout else "network") from None
    except (ValueError, LookupError, AttributeError, TypeError):
        raise _Failure("output") from None


def _config_paths() -> tuple[Path, Path]:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    system = (Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "OpenAI/Codex"
              if os.name == "nt" else Path("/etc/codex"))
    return system / "config.toml", home / "config.toml"


def codex_stamp(executable: str | None) -> tuple:
    """Compare locally only. No file contents, account identifiers or credentials."""
    def stamp(path: Path) -> tuple:
        name = os.path.normcase(os.path.abspath(path))
        try:
            info = path.stat()
        except FileNotFoundError:
            return name, False
        return name, True, info.st_mtime_ns, info.st_size, info.st_dev, info.st_ino

    binary = stamp(Path(executable)) if executable else (None, False)
    return binary, *(stamp(path) for path in _config_paths())


def _codex_servers() -> set[str]:
    """Only match server declarations; model selection and auth stay in Codex."""
    # mcp_servers={} merges with existing servers in Codex 0.180. Disable each
    # server by name. "codex mcp list" is unsuitable: it probes OAuth endpoints.
    servers = set()
    for path in _config_paths():
        if not path.is_file() or not path.stat().st_size:
            continue
        # Match metadata directly in the read-only mapping, not the config's values
        # (which may contain private headers). No auth files or profile copies.
        with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
            header = rb'''(?m)^(?:\xef\xbb\xbf)?[ \t]*(?:\[[ \t]*)?["']?mcp_servers["']?(?=[ \t]*[.\]=])'''
            name = re.compile(rb'''[ \t]*\.[ \t]*(["']?)([\w-]+)\1[ \t]*[.\]=]''')
            empty = re.compile(rb'''\s*=\s*\{\s*\}|\s*\](?:\s|#[^\n]*)*(?:\[|\Z)''')
            for match in re.finditer(header, buf):
                if empty.match(buf, match.end()):
                    continue
                server = name.match(buf, match.end())
                if not server:
                    # An inline server map cannot be safely disabled by guessing names.
                    raise _Failure("isolation")
                servers.add(server[2].decode("ascii"))
    return servers


def _restrict_tools(cli: list[str], env: dict[str, str]) -> None:
    # In 0.180 the bundled model can force Code Mode despite --disable code_mode.
    # Keep its native transport, effort levels, pricing tiers and default selection.
    proc = subprocess.run(
        [*cli, "debug", "models", "--bundled"], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env=dict(env, CODEX_HOME=env["TEMP"]), creationflags=_NO_WINDOW,
    )
    if proc.returncode:
        raise _Failure("config", "catalog")
    try:
        catalog = json.loads(proc.stdout)
        if not catalog["models"]:
            raise _Failure("config", "catalog")
        for entry in catalog["models"]:
            entry.update(
                shell_type="disabled", tool_mode="direct", node_repl_disabled=True,
                apply_patch_tool_type=None, experimental_supported_tools=[],
                supports_search_tool=False, multi_agent_version=None, input_modalities=["text"],
            )
    except (ValueError, LookupError, AttributeError, TypeError):
        raise _Failure("config", "catalog") from None
    Path("model.json").write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")


def _codex_result(proc: subprocess.CompletedProcess) -> bytes:
    # --json separates diagnostics from the echoed input. Never classify a warning
    # about a local feature as the final failure or forward diagnostics to the GUI.
    exit_flag = {0: "exit_ok", 1: "exit_1", 2: "exit_2"}.get(proc.returncode, "exit_other")
    flags = {"exec", exit_flag}
    if not proc.stdout:
        flags.add("no_stdout")
    errors: list[str] = []
    reply = ""
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            flags.add("non_json")
            continue
        if not isinstance(event, dict):
            flags.add("non_json")
            continue
        kind = event.get("type")
        if kind in _EVENTS:
            flags.add(_EVENTS[kind])
        if kind == "turn.failed":
            failure = event.get("error")
            if isinstance(failure, dict):
                errors.append(" ".join(str(v) for v in failure.values()))
            elif failure:
                errors.append(str(failure))
        elif kind == "error":
            errors.append(str(event.get("message", "")))
        elif kind == "item.completed" and isinstance(event.get("item"), dict):
            item = event["item"]
            if item.get("type") == "agent_message":
                flags.add("assistant_message")
                reply = item.get("text")
            elif item.get("type") == "error":
                if item.get("severity") == "warning":
                    flags.add("warning")
                else:
                    flags.add("error_item")
                    errors.append(str(item.get("message", "")))
        elif kind not in _EVENTS:
            flags.add("unknown_event")

    # As with V1's -o, keep an explicitly completed final answer if only shutdown
    # failed. Never use an intermediate message from a failed turn.
    if ("turn_failed" not in flags and isinstance(reply, str) and reply.strip()
            and (not proc.returncode or "turn_completed" in flags)):
        return reply.encode("utf-8")
    stderr = "\n".join(line for line in proc.stderr.decode("utf-8", "replace").splitlines()
                       if not line.lower().startswith("warning:"))
    if stderr:
        flags.add("stderr")
    # A generic "turn failed" can follow a more specific event. Keep all the
    # evidence inside this process, newest first, with stderr as a last resort.
    details = [*reversed(errors), stderr]
    category = "unknown" if proc.returncode or errors or "turn_failed" in flags else "output"
    for detail in details:
        code = _classify(detail)
        if code != "unknown":
            category = code
            break
    text = "\n".join(details).casefold()
    flags.update(name for name, pattern in _MARKERS.items() if re.search(pattern, text, re.MULTILINE))
    flags.update(f"http_{s}" for s in _HTTP_STATUS.findall(text) if f"http_{s}" in _HTTP_FLAGS)
    if (not proc.stdout.strip() and category in ("startup", "unknown")
            and flags.intersection({"storage", "access_denied", "file_locked", "state_io", "home_io"})):
        if "file_locked" in flags:
            category = "home_locked"
        elif "cli_init" in flags and "access_denied" in flags:
            category = "init_denied"
        else:
            category = "storage"
    raise _Failure(category, *sorted(flags))


def _codex(request: dict) -> bytes:
    cli = request["cli"]
    servers = _codex_servers()
    # Keep disposable state in the job directory, including explicit user log_dir
    # overrides. Codex still needs its original writable home for login/runtime state.
    cwd = Path.cwd()
    temp = str(cwd / "tmp")
    env = dict(os.environ, TEMP=temp, TMP=temp, TMPDIR=temp, RUST_LOG="off")
    try:
        for directory in ("state", "logs", "tmp"):
            (cwd / directory).mkdir(exist_ok=True)
        Path("system.txt").write_text(request["system"], encoding="utf-8")
        Path("schema.json").write_text(json.dumps(request["schema"]), encoding="utf-8")
    except OSError:
        raise _Failure("workspace", "workspace") from None
    _restrict_tools(cli, env)
    cmd = [
        *cli, "exec", "--json", "--skip-git-repo-check",
        "--ephemeral", "--no-read-memories", "--no-subagents", "--web-search", "disabled",
        "--color", "never", "-s", "read-only", "--effort", request["effort"],
        "--output-schema", "schema.json",
    ]
    if request["model"]:
        cmd.extend(("-m", request["model"]))
    for flag in (
        "shell_tool", "unified_exec", "shell_snapshot", "view_image", "image_generation",
        "multi_agent", "multi_agent_v2", "code_mode", "code_mode_host", "goals",
        "plugins", "apps", "hooks", "browser_use", "computer_use", "memories",
        "skill_mcp_dependency_install", "mentions_v2", "default_mode_request_user_input",
        "host_skills_read", "config_tools", "sleep_tool",
    ):
        cmd.extend(("--disable", flag))
    for server in sorted(servers):
        cmd.extend(("-c", f"mcp_servers.{server}.enabled=false", "-c", f"mcp_servers.{server}.required=false"))
    root = cwd.as_posix()
    for config in (
        f'model_catalog_json="{root}/model.json"', 'approval_policy="never"', 'history.persistence="none"',
        f'model_instructions_file="{root}/system.txt"',
        f'sqlite_home="{root}/state"', f'log_dir="{root}/logs"',
        "analytics.enabled=false", "check_for_update_on_startup=false",
        "otel.log_user_prompt=false", "otel.log_agent_responses=false",
        "project_doc_max_bytes=0", "project_root_markers=[]", "include_environment_context=false",
        "skills.include_instructions=false", "skills.bundled.enabled=false",
        "features.skip_host_skill_discovery=true", "notify=[]",
    ):
        cmd.extend(("-c", config))
    # Chat text lives in JSON strings. Escape $ before Codex can expand a $skill mention.
    prompt = request["prompt"].replace("$", r"\u0024")
    if codex_stamp(cli[0]) != tuple(map(tuple, request["stamp"])):
        raise _Failure("changed", "before_exec")
    proc = subprocess.run(
        [*cmd, "-"], input=prompt.encode("utf-8"), stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=env,
        creationflags=_NO_WINDOW,
    )
    return _codex_result(proc)


if __name__ == "__main__":
    stage = "input"
    try:
        os.environ.pop("SSLKEYLOGFILE", None)
        request = json.load(sys.stdin.buffer)
        if "cli" in request:
            if os.name == "nt":
                stage = "job"
                _join_private_job()
            stage = "cli"
            output = _codex(request)
        else:
            stage = "api"
            output = _api(request)
        sys.stdout.buffer.write(output)
    except _Failure as exc:
        category, *flags = exc.args
        print(category, stage, *[flag for flag in flags if flag in DIAGNOSTIC_FLAGS])
        sys.exit(1)
    except OSError:
        print("startup", stage)
        sys.exit(1)
    except Exception:
        print("unknown", stage, "worker")
        sys.exit(1)
