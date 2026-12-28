"""Window selection and explicit card actions. Never locate a chat by title."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

from .. import win32_utils as win
from ..win32_utils import WindowInfo, is_background_only

__all__ = [
    "ChatTarget", "list_chat_targets", "validate_target", "is_background_only",
    "paste_to_target", "send_to_back", "restore_behind",
]


@dataclass(frozen=True)
class ChatTarget:
    hwnd: int
    pid: int
    title: str = field(repr=False)
    class_name: str
    process_started: int


# 4.x uses the same native Qt class for chats and several app surfaces.
_NON_CHAT = {
    "设置", "設定", "微信设置", "微信設定", "登录", "登入", "登录微信", "微信登录",
    "微信更新", "关于微信", "關於微信", "微信安全中心", "微信支付", "微信音视频通话",
    "微信語音/視訊通話", "语音通话", "视频通话", "视频号", "視訊號", "朋友圈", "收藏",
    "聊天文件", "微信檔案", "文件管理", "文件管理器", "文件预览", "图片和视频", "圖片和影片",
    "图片查看器", "图片预览", "消息阅读", "訊息閱讀", "群公告", "群組公告", "群接龙",
    "聊天信息", "群聊设置", "通讯录", "通訊錄", "通讯录管理", "通訊錄管理", "名片",
    "添加朋友", "添加好友", "新增朋友", "选择联系人", "選擇聯絡人", "发起群聊", "转发",
    "小程序", "小程式", "看一看", "搜一搜", "搜索", "搜尋", "公众号", "公眾號", "官方帳號",
    "订阅号", "服务号", "新消息", "消息通知", "提示", "确认", "发送文件",
    "settings", "preferences", "login", "log in", "moments", "favorites", "channels",
    "photos and videos", "images and videos", "chat files", "file manager", "file preview",
    "contacts", "manage contacts", "add contacts", "select contacts", "group notice",
    "mini programs", "top stories", "search", "official accounts", "voice call", "video call",
    "weixin voice & video calls", "wechat voice & video calls", "new messages",
}
_HISTORY = re.compile(r"聊天[记紀記][录錄]|(?:chat|message) history")
_PREVIEW = re.compile(r"\.(?:png|jpe?g|gif|webp|bmp|mp4|mov|avi|pdf|docx?|xlsx?|pptx?)$")


def _is_chat_title(title: str) -> bool:
    # Accept a nickname alone and app-decorated captions in either order.
    key = win.caption_key(title)
    parts = (win.caption_key(part) for part in re.split(r"\s*[-–—|:]\s*", key))
    names = [part for part in parts if part and not win.is_wechat_app_title(part)]
    return bool(names) and not _HISTORY.search(key) and not any(
        name in _NON_CHAT or _PREVIEW.search(name) for name in names
    )


def _inspect(hwnd: int) -> tuple[ChatTarget, WindowInfo] | None:
    snapshot = win.inspect_wechat_window(hwnd, main=False)
    if snapshot is None:
        return None
    info, pid, started = snapshot
    if not _is_chat_title(info.title):
        return None
    return ChatTarget(info.hwnd, pid, info.title, info.class_name, started), info


def list_chat_targets() -> list[ChatTarget]:
    """Keep distinct HWNDs even for identical nicknames. Never select one here."""
    targets = []
    for hwnd in win.top_level_hwnds():
        if not win.user32.IsWindowVisible(hwnd) or not win.user32.IsWindowEnabled(hwnd):
            continue
        snapshot = _inspect(hwnd)
        if snapshot is None:
            continue
        target, info = snapshot
        # A minimized window's rectangle may be a tiny off-screen icon.
        if not win.user32.IsIconic(hwnd):
            if info.width < 280 or info.height < 280 or not win.has_chat_frame(info, target.pid):
                continue
        targets.append(target)
    return targets


def validate_target(target: ChatTarget) -> WindowInfo | None:
    """A missing or changed identity is terminal. Never search for a replacement."""
    snapshot = _inspect(target.hwnd)
    if snapshot is None or snapshot[0] != target:
        return None
    return snapshot[1]


def paste_to_target(target: ChatTarget, still_current: Callable[[], bool] | None = None) -> bool:
    """The caller has already copied the reply. False means leave it at that."""
    return win.paste_if_verified(
        target.hwnd, target.pid, lambda: validate_target(target) is not None, still_current
    )


def send_to_back(target: ChatTarget) -> bool:
    return validate_target(target) is not None and win.lower_normal_window(target.hwnd)


def restore_behind(target: ChatTarget) -> bool:
    """Only for an explicit restore click. True means the lower request was accepted."""
    hwnd = target.hwnd
    if validate_target(target) is None or not win.restore_minimized_no_activate(hwnd):
        return False
    # The owner processes ShowWindowAsync on its own queue. Don't pump UI events,
    # keep retrying, or start another restore if the application is unresponsive.
    for attempt in range(11):
        if attempt:
            time.sleep(0.012)
        if not win.user32.IsWindowVisible(hwnd):
            return False
        if not win.user32.IsIconic(hwnd):
            return validate_target(target) is not None and win.lower_normal_window(hwnd, asynchronous=True)
    return False
