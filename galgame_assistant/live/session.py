"""One reader and at most one model request per explicitly bound chat."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from threading import Event, Thread
from time import monotonic
from typing import Callable

from ..models import AnalysisResult, AppSettings
from ..prompts import build_live_prompt
from ..providers.live import LiveProviderError, generate_live_replies, live_config_stamp
from ..storage import Storage
from .reader import WindowReader
from .stream import ChatStream, Turn
from .types import CaptureDenied, ChatLine, ReadUnavailable
from .windows import ChatTarget, is_background_only, validate_target


@dataclass(frozen=True)
class Binding:
    target: ChatTarget
    mode: str = "auto"
    use_profile: bool = False
    demo: bool = False
    use_picker: bool = False
    route: tuple | None = field(default=None, repr=False)


@dataclass(frozen=True)
class LiveView:
    phase: str = "starting"
    detail: str = "正在确认最新位置，不分析已有消息"
    source: str = ""
    result: AnalysisResult | None = field(default=None, repr=False)
    diagnostic: tuple[str, ...] = ()


class ReplyTask(Thread):
    """One cancellable call, with the same four-choice checks in setup and live use."""

    def __init__(self, turn: Turn, generate: Callable[[Turn, Event], AnalysisResult]):
        super().__init__(name="GalLove-reply", daemon=True)
        self.turn = turn
        self.cancel = Event()
        self._generate = generate
        self.outcome = LiveView("error", "生成失败，请检查模型和登录状态后重试")

    def run(self) -> None:
        try:
            result = self._generate(self.turn, self.cancel)
            texts = {"".join(o.reply.split()) for o in result.options}
            if (len(result.options) != 4 or len(texts) != 4 or "" in texts
                    or any(o.risk == "high" for o in result.options)):
                self.outcome = LiveView("error", "模型没有给出 4 条不同的可用回复，请重试")
                return
            # The incoming bubbles, not a generated summary, identify this turn.
            result = replace(result, detected_her_message=self.turn.text)
            self.outcome = LiveView("result", "已生成 4 条回复", result=result)
        except LiveProviderError as exc:
            # The live provider reports only fixed, sanitized diagnostics.
            # An OS denial is not a failed message. End the session instead
            # of continually relaunching a blocked CLI on each new arrival.
            permanent = exc.category in ("changed", "home_readonly", "init_denied")
            self.outcome = LiveView(
                "lost" if permanent else "error", str(exc),
                diagnostic=(exc.category, *exc.diagnostic),
            )
        except Exception:
            # Providers may put a prompt, an API response or a path in the error.
            # None of those belong on a background overlay or in notifications.
            return


class ReplyFlow:
    """The same incoming-message path for a bound reader and a synthetic self-check."""

    def __init__(self, generate: Callable[[Turn, Event], AnalysisResult]):
        self._generate = generate
        self.stream = ChatStream()
        self.request: ReplyTask | None = None
        self._outcome: LiveView | None = None
        self.stopping = Event()
        self._retry = Event()

    def retry(self) -> None:
        self._retry.set()

    def stop(self) -> None:
        self.stopping.set()
        request = self.request
        if request is not None:
            request.cancel.set()

    def observe(self, lines: tuple[ChatLine, ...], source: str, now: float) -> LiveView:
        if self.stopping.is_set():
            return LiveView("stopped", "")
        stream = self.stream
        previous = stream.revision
        stream.observe(lines, now)
        if stream.revision != previous:
            self._outcome = None
            self._retry.clear()
            if self.request is not None:
                self.request.cancel.set()
        if not stream.aligned:
            return LiveView("blocked", "请回到聊天底部。若仍未恢复，暂停后继续以重新定位。", source)
        if self.request is not None and not self.request.is_alive():
            finished, self.request = self.request, None
            if not finished.cancel.is_set() and finished.turn.revision == stream.revision:
                self._outcome = finished.outcome
                if self._outcome.result is not None:
                    stream.presented(finished.turn.revision)
        if self._retry.is_set():
            self._retry.clear()
            self._outcome = None
        if self._outcome is not None:
            return replace(self._outcome, source=source)
        if not stream.pending:
            return LiveView("watching", "等待对方的新消息", source)

        turn = stream.ready(now)
        if turn is None:
            return LiveView("collecting", f"收到 {stream.pending} 条消息，正在合并", source)
        if self.request is None and not self.stopping.is_set():
            self.request = ReplyTask(turn, self._generate)
            self.request.start()
        return LiveView("generating", f"正在为 {stream.pending} 条消息生成回复", source)


class LiveSession(Thread):
    """All stream mutations happen here; the GUI only reads immutable views.

    The reader continues while the model works. A result is published only
    after another successful read of the same target and turn.
    """

    interval = 0.48
    recovery_interval = 1.25

    def __init__(self, binding: Binding, settings: AppSettings, storage: Storage, *, grant=None):
        super().__init__(name="GalLove-watch", daemon=True)
        self.binding = binding
        self._grant = grant
        self._settings = replace(settings, provider="mock") if binding.demo else replace(settings)
        self._route = binding.route if binding.route is not None else live_config_stamp(self._settings)
        self._storage = storage
        self.flow = ReplyFlow(self._generate)
        self._stopping = self.flow.stopping
        self._view = LiveView()
        self._last_read = monotonic()

    @property
    def view(self) -> LiveView:
        current = self._view
        if current.phase not in ("lost", "blocked", "permission", "stopped") and monotonic() - self._last_read > 5:
            return LiveView("blocked", "读取时间较长，正在等待微信响应")
        return current

    def is_current(self, result: AnalysisResult) -> bool:
        return (not self._stopping.is_set() and self.view.result is result
                and validate_target(self.binding.target) is not None)

    def retry(self) -> None:
        if self.view.phase == "error":
            self.flow.retry()

    def stop(self) -> None:
        self.flow.stop()
        self._view = LiveView("stopped", "")

    def _generate(self, turn: Turn, cancel: Event) -> AnalysisResult:
        profile, memories = None, ()
        if self.binding.use_profile:
            profile = self._storage.get_profile(self._settings.active_profile_id)
            memories = self._storage.get_relevant_memories(
                profile.id, turn.text[-600:], limit=6, require_match=True,
            )
        prompt = build_live_prompt(turn, profile, memories)
        if self._stopping.is_set() or cancel.is_set() or validate_target(self.binding.target) is None:
            raise InterruptedError
        if self._route:
            return generate_live_replies(self._settings, prompt, cancel, expected_stamp=self._route)
        return generate_live_replies(self._settings, prompt, cancel)

    def _read_once(self, reader: WindowReader) -> LiveView:
        target = self.binding.target
        lost = LiveView("lost", "独立窗口已关闭或身份变化，请重新选择")
        if validate_target(target) is None:
            return lost
        hidden = is_background_only(target.hwnd)
        try:
            lines = reader.read(hidden)
        except CaptureDenied as exc:
            return LiveView("permission", str(exc))
        except ReadUnavailable as exc:
            return LiveView("blocked", str(exc))
        if validate_target(target) is None:
            return lost
        if reader.source == "OCR" and is_background_only(target.hwnd):
            return LiveView("blocked", "请还原独立窗口，或使用「置后」")
        if any(line.role not in ("her", "me") or not line.text.strip() for line in lines):
            return LiveView("blocked", "暂时无法判断消息方向，请检查独立窗口")
        self._last_read = monotonic()
        return self.flow.observe(lines, reader.source, self._last_read)

    def run(self) -> None:
        if self.binding.use_picker and self._grant is None:
            self._view = LiveView("permission", "请在系统选窗中确认这个独立聊天")
            return
        granted_capture = None
        if self._grant is not None:
            from .grant import GrantedCapture

            granted_capture = lambda: GrantedCapture(self._grant, self.binding.target)
        reader = WindowReader(self.binding.target.hwnd, self.binding.mode, granted_capture=granted_capture)
        try:
            while not self._stopping.is_set():
                start = monotonic()
                try:
                    view = self._read_once(reader)
                except Exception:
                    view = LiveView("blocked", "读取异常，请检查窗口或暂停后继续")
                if self._stopping.is_set():
                    break
                if view != self._view or view.result is not self._view.result:
                    self._view = view
                if view.phase in ("lost", "permission"):
                    break
                interval = self.recovery_interval if view.phase == "blocked" else self.interval
                self._stopping.wait(max(0.08, interval - (monotonic() - start)))
        finally:
            self.flow.stop()
            reader.close()
            self._grant = None
            if self.flow.request is not None:
                self.flow.request.join(timeout=2)
