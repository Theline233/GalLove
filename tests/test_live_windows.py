"""Synthetic windows only. Never enumerate the host desktop or inject input."""

from __future__ import annotations

import ctypes
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from dataclasses import FrozenInstanceError, dataclass, replace
from unittest.mock import Mock, call, patch

from galgame_assistant import win32_utils as win
from galgame_assistant.live import windows


class CaptionTests(unittest.TestCase):
    def test_nickname_group_and_decorated_captions(self):
        for title in (
            "小夏", "小夏 🌻", "微信小助手", "文件传输助手", "周末散步（3）", "小夏 - 微信",
            "WeChat - Alice", "Weixin – Li-Li", "[2] 小夏", "小夏 (3) - WeChat",
        ):
            with self.subTest(title=title):
                self.assertTrue(windows._is_chat_title(title))

    def test_app_badges_and_non_chat_surfaces(self):
        for title in (
            "", "  ", "微信", " WeChat ", "WEIXIN", "微信(2)", "(99+) 微信", "微信（2 条新消息）",
            "[8] Weixin", "WeChat [5]", "微信电脑版", "微信 - WeChat", "微信 - 设置", "設定",
            "朋友圈", "视频号", "通讯录管理", "添加朋友", "Chat Files", "圖片和影片", "demo.jpg",
            "小夏的聊天记录", "聊天記錄 - 小夏", "Chat History: Alice", "Settings - Weixin",
            "小程序", "微信音视频通话", "微信支付", "登录", "文件管理器", "群公告", "图片和视频",
        ):
            with self.subTest(title=title):
                self.assertFalse(windows._is_chat_title(title))

    def test_identity_is_immutable_and_captions_are_not_in_repr(self):
        target = windows.ChatTarget(5, 77, "小夏", "ChatWnd", 123)
        with self.assertRaises(FrozenInstanceError):
            target.hwnd = 6
        self.assertNotIn(target.title, repr(target))
        self.assertNotIn(target.title, repr(win.WindowInfo(5, "小夏", "ChatWnd", 0, 0, 10, 10)))

    def test_no_windows_backend(self):
        with patch.object(win, "IS_WINDOWS", False):
            target = windows.ChatTarget(5, 77, "小夏", "ChatWnd", 123)
            self.assertEqual(windows.list_chat_targets(), [])
            self.assertIsNone(windows.validate_target(target))
            self.assertTrue(windows.is_background_only(5))
            self.assertFalse(windows.paste_to_target(target))
            self.assertFalse(windows.send_to_back(target))
            self.assertFalse(windows.restore_behind(target))
            self.assertIsNone(win.find_wechat_window())
            self.assertFalse(win.activate_and_paste(5))


@dataclass
class FakeWindow:
    title: str = "小夏"
    cls: str = "Qt51514QWindowIcon"
    exe: str = "Weixin.exe"
    pid: int = 412
    started: int = 0x01DC1234_FEDCBA98
    visible: bool = True
    iconic: bool = False
    enabled: bool = True
    style: int = 0
    frame: int = 0x30000
    owner: int = 0
    size: tuple[int, int] = (550, 720)


@unittest.skipUnless(win.IS_WINDOWS, "Win32 ctypes structures")
class WindowsTests(unittest.TestCase):
    hwnd = 0xBAD01111
    app = 900
    editor = 901

    def setUp(self):
        self.u = self.enterContext(patch.object(win, "user32", Mock()))
        self.k = self.enterContext(patch.object(win, "kernel32", Mock()))
        self.delay = self.enterContext(patch.object(win.time, "sleep"))
        self.chat = FakeWindow()
        self.windows = {self.hwnd: self.chat}
        self.target = windows.ChatTarget(
            self.hwnd, self.chat.pid, self.chat.title, self.chat.cls, self.chat.started
        )
        self.focus = self.editor
        self.active = self.hwnd
        self.flags = 1  # GUI_CARETBLINKING
        self.roots = {self.editor: self.hwnd}
        self.pids = {self.editor: self.chat.pid, self.app: os.getpid()}
        self.u.EnumWindows.side_effect = lambda cb, arg: all(cb(h, arg) for h in self.windows)
        self.u.IsWindow.side_effect = lambda h: h in self.windows
        self.u.IsWindowVisible.side_effect = lambda h: h in self.windows and self.windows[h].visible
        self.u.IsWindowEnabled.side_effect = lambda h: h == self.editor or self.windows[h].enabled
        self.u.IsIconic.side_effect = lambda h: self.windows[h].iconic
        self.u.IsZoomed.return_value = False
        self.u.GetWindow.side_effect = lambda h, flag: self.windows[h].owner
        self.u.GetWindowLongW.side_effect = lambda h, flag: (
            self.windows[h].style if flag == win.GWL_EXSTYLE else self.windows[h].frame
        )
        self.u.FindWindowExW.return_value = None
        self.u.GetAncestor.side_effect = lambda h, flag: self.roots.get(h, h)
        self.u.GetWindowThreadProcessId.side_effect = self._owner
        self.u.GetWindowRect.side_effect = self._rect
        self.u.GetClassNameW.side_effect = lambda h, buf, n: self._write(buf, self.windows[h].cls)
        self.u.GetWindowTextLengthW.side_effect = lambda h: self._length(self.windows[h].title)
        self.u.GetWindowTextW.side_effect = lambda h, buf, n: self._write(buf, self.windows[h].title)
        self.u.GetForegroundWindow.return_value = self.hwnd
        self.u.GetGUIThreadInfo.side_effect = self._gui
        self.u.GetAsyncKeyState.return_value = 0
        self.u.SendInput.return_value = 4
        self.k.OpenProcess.side_effect = lambda flags, inherit, pid: pid
        self.k.QueryFullProcessImageNameW.side_effect = self._image
        self.k.GetProcessTimes.side_effect = self._times

    def _owner(self, hwnd, ptr):
        ptr._obj.value = self.pids[hwnd] if hwnd in self.pids else self.windows[hwnd].pid
        return 55

    def _rect(self, hwnd, ptr):
        ptr._obj.right, ptr._obj.bottom = self.windows[hwnd].size
        return True

    def _length(self, text):
        return len(text.encode("utf-16-le")) // 2

    def _write(self, buf, text):
        buf.value = text
        return self._length(text)

    def _process(self, pid):
        return next(spec for spec in self.windows.values() if spec.pid == pid)

    def _image(self, pid, flags, buf, count):
        count._obj.value = self._write(buf, "D:\\示例\\定制路径\\" + self._process(pid).exe)
        return True

    def _times(self, pid, created, *rest):
        stamp = self._process(pid).started
        created._obj.dwHighDateTime = stamp >> 32
        created._obj.dwLowDateTime = stamp & 0xFFFFFFFF
        return True

    def _gui(self, tid, ptr):
        self.assertEqual(tid, 0)
        self.assertEqual(ptr._obj.cbSize, ctypes.sizeof(win.GUITHREADINFO))
        ptr._obj.hwndActive, ptr._obj.hwndFocus = self.active, self.focus
        ptr._obj.flags = self.flags
        return True

    def test_enumeration_requires_process_class_caption_and_independent_window(self):
        self.windows.update({
            2: FakeWindow(cls="ChatWnd", exe="WECHAT.EXE", pid=413),
            3: FakeWindow(cls="mmui::ChatSingleWindow", title="小夏 🌻"),
            4: FakeWindow(cls="Qt6QWindowIcon", title="WeChat - Alice"),
            5: FakeWindow(cls="WeChatMainWndForPC", exe="WeChat.exe", pid=413),
            6: FakeWindow(title="微信（3）"),
            7: FakeWindow(title="设置"),
            8: FakeWindow(cls="Qt51514QWindowToolSaveBits"),
            9: FakeWindow(cls="mmui::SearchMsgUniqueChatWindow"),
            10: FakeWindow(cls="ChatWnd"),  # wrong executable for 3.x
            11: FakeWindow(exe="Weixin.exe.bak", pid=415),
            12: FakeWindow(exe="Other.exe", pid=416),
            13: FakeWindow(style=win.WS_EX_TOOLWINDOW),
            14: FakeWindow(style=win.WS_EX_NOACTIVATE),
            15: FakeWindow(style=win.WS_EX_DLGMODALFRAME),
            16: FakeWindow(owner=self.hwnd),
            17: FakeWindow(size=(200, 80)),
            18: FakeWindow(visible=False),
            19: FakeWindow(enabled=False),
            20: FakeWindow(cls="Chrome_WidgetWin_1"),
            21: FakeWindow(iconic=True, size=(160, 28)),
            22: FakeWindow(cls="ChatWnd", exe="WeChatAppEx.exe", pid=417),
        })
        targets = windows.list_chat_targets()
        self.assertEqual([t.hwnd for t in targets], [self.hwnd, 2, 3, 4, 21])
        self.assertEqual(targets[0], self.target)
        self.assertEqual(targets[0].title, targets[1].title)
        self.assertEqual(targets[2].title, "小夏 🌻")
        self.assertNotIn(12, {c.args[0] for c in self.u.GetWindowTextW.call_args_list})
        self.assertEqual(self.k.CloseHandle.call_count, self.k.OpenProcess.call_count)
        for invocation in self.k.OpenProcess.call_args_list:
            self.assertEqual(invocation.args[:2], (0x1000, False))

    def test_qt_popup_requires_frame_or_same_process_renderer(self):
        self.chat.frame = 0
        self.assertEqual(windows.list_chat_targets(), [])
        self.u.FindWindowExW.side_effect = lambda h, after, cls, title: (
            self.editor if h == self.hwnd and cls == "MMUIRenderSubWindowHW" and title is None else None
        )
        self.assertEqual(windows.list_chat_targets(), [self.target])
        self.pids[self.editor] += 1
        self.assertEqual(windows.list_chat_targets(), [])
        self.chat.visible = False
        self.assertIsNotNone(windows.validate_target(self.target))

    def test_process_query_errors_fail_closed_and_close_handles(self):
        for api in ("OpenProcess", "QueryFullProcessImageNameW", "GetProcessTimes"):
            with self.subTest(api=api), patch.object(self.k, api, return_value=0):
                self.k.CloseHandle.reset_mock()
                self.assertIsNone(windows.validate_target(self.target))
                self.assertEqual(self.k.CloseHandle.call_count, int(api != "OpenProcess"))
        self.chat.started = 0
        self.assertEqual(windows.list_chat_targets(), [])
        self.u.GetWindowTextW.assert_not_called()

    def test_lost_or_reused_handle_never_searches_for_same_name(self):
        for change in (
            {"pid": 999}, {"started": self.target.process_started + 1}, {"title": "小夏 "},
            {"title": "小夏 (2)"}, {"cls": "Qt6QWindowIcon"}, {"exe": "WeixinHelper.exe"},
        ):
            with self.subTest(change=change):
                self.windows[self.hwnd] = replace(self.chat, **change)
                self.assertIsNone(windows.validate_target(self.target))
                self.assertFalse(windows.paste_to_target(self.target))
                self.assertFalse(windows.send_to_back(self.target))
        self.windows = {7: self.chat}
        self.assertIsNone(windows.validate_target(self.target))
        self.u.EnumWindows.assert_not_called()
        self.u.SetWindowPos.assert_not_called()
        self.u.SetForegroundWindow.assert_not_called()
        self.u.SendInput.assert_not_called()

    def test_pid_changes_during_window_query(self):
        def replaced(hwnd, ptr):
            self.chat.pid += 1
            return self._rect(hwnd, ptr)

        self.u.GetWindowRect.side_effect = replaced
        self.assertIsNone(windows.validate_target(self.target))

    def test_hidden_and_iconic_are_still_valid_but_never_activated_or_reordered(self):
        self.assertFalse(windows.is_background_only(self.hwnd))
        for state in ({"iconic": True, "size": (160, 28)}, {"visible": False, "size": (0, 0)}):
            self.windows[self.hwnd] = replace(self.chat, **state)
            self.assertTrue(windows.is_background_only(self.hwnd))
            info = windows.validate_target(self.target)
            self.assertEqual((info.width, info.height), state["size"])
            self.assertFalse(windows.paste_to_target(self.target))
            self.assertFalse(windows.send_to_back(self.target))
        self.u.SetWindowPos.assert_not_called()
        self.u.SetForegroundWindow.assert_not_called()
        self.u.ShowWindow.assert_not_called()
        self.u.SendInput.assert_not_called()

    def test_send_to_back_only_changes_z_order_of_a_normal_target(self):
        self.chat.style = win.WS_EX_TOPMOST
        self.assertFalse(windows.send_to_back(self.target))
        self.chat.style = 0
        self.u.IsZoomed.return_value = True
        self.assertFalse(windows.send_to_back(self.target))
        self.u.IsZoomed.return_value = False
        self.chat.enabled = False
        self.assertFalse(windows.send_to_back(self.target))
        self.chat.enabled = True
        self.assertTrue(windows.send_to_back(self.target))
        self.u.SetWindowPos.assert_called_once_with(self.hwnd, 1, 0, 0, 0, 0, 0x0213)
        self.u.SetForegroundWindow.assert_not_called()
        self.u.SendInput.assert_not_called()
        self.u.SetWindowPos.return_value = 0
        self.assertFalse(windows.send_to_back(self.target))

    def _minimized(self, *, size=(550, 720), flags=0, show_cmd=2):
        self.chat.iconic = True
        self.chat.size = (160, 28)

        def placement(hwnd, ptr):
            self.assertEqual(hwnd, self.hwnd)
            wp = ptr._obj
            self.assertEqual(wp.length, ctypes.sizeof(win.WINDOWPLACEMENT))
            wp.showCmd, wp.flags = show_cmd, flags
            wp.rcNormalPosition = wintypes.RECT(-1920, 0, size[0] - 1920, size[1])
            return True

        def monitor(handle, ptr):
            self.assertEqual(ptr._obj.cbSize, ctypes.sizeof(win.MONITORINFO))
            ptr._obj.rcMonitor = wintypes.RECT(-1920, 0, 0, 1080)
            return True

        self.u.GetWindowPlacement.side_effect = placement
        self.u.MonitorFromWindow.return_value = 11
        self.u.GetMonitorInfoW.side_effect = monitor
        self.u.ShowWindowAsync.return_value = True
        self.u.SetWindowPos.return_value = True

    def test_explicit_restore_waits_for_same_window_and_lowers_without_activation(self):
        self._minimized()
        self.assertFalse(windows.send_to_back(self.target))
        self.u.ShowWindowAsync.assert_not_called()
        self.delay.side_effect = lambda delay: setattr(self.chat, "iconic", False)
        self.assertTrue(windows.restore_behind(self.target))
        self.delay.assert_called_once()
        self.u.ShowWindowAsync.assert_called_once_with(self.hwnd, 4)
        self.u.SetWindowPos.assert_called_once_with(self.hwnd, 1, 0, 0, 0, 0, 0x4213)
        self.u.ShowWindow.assert_not_called()
        self.u.SetForegroundWindow.assert_not_called()
        self.u.BringWindowToTop.assert_not_called()
        self.u.SendInput.assert_not_called()
        self.u.EnumWindows.assert_not_called()

    def test_restore_refuses_normal_hidden_disabled_pinned_or_lost_windows(self):
        self._minimized()
        for change in (
            {"iconic": False}, {"visible": False}, {"enabled": False},
            {"style": win.WS_EX_TOPMOST}, {"title": "另一个联系人"}, {"started": 1},
        ):
            with self.subTest(change=change):
                self.windows[self.hwnd] = replace(self.chat, **change)
                self.assertFalse(windows.restore_behind(self.target))
        self.windows.clear()
        self.assertFalse(windows.restore_behind(self.target))
        self.u.ShowWindowAsync.assert_not_called()
        self.u.SetWindowPos.assert_not_called()

    def test_restore_refuses_maximized_fullscreen_or_unknown_placement(self):
        for state in (
            {"flags": 2}, {"show_cmd": 3}, {"size": (1920, 1080)},
            {"size": (1936, 1096)}, {"size": (0, 720)},
        ):
            with self.subTest(state=state):
                self._minimized(**state)
                self.assertFalse(windows.restore_behind(self.target))
        self._minimized()
        self.u.IsZoomed.return_value = True
        self.assertFalse(windows.restore_behind(self.target))
        self.u.IsZoomed.return_value = False
        self.u.MonitorFromWindow.return_value = None
        self.assertFalse(windows.restore_behind(self.target))
        self.u.GetWindowPlacement.side_effect = None
        self.u.GetWindowPlacement.return_value = False
        self.assertFalse(windows.restore_behind(self.target))
        self.u.ShowWindowAsync.assert_not_called()
        self.u.SetWindowPos.assert_not_called()

    def test_restore_does_not_lower_replaced_hidden_or_newly_pinned_window(self):
        for change in ({"started": 1234}, {"visible": False}, {"style": win.WS_EX_TOPMOST}):
            with self.subTest(change=change):
                self._minimized()
                self.windows[self.hwnd] = self.chat

                def switched(delay):
                    self.windows[self.hwnd] = replace(self.chat, iconic=False, **change)

                self.delay.side_effect = switched
                self.assertFalse(windows.restore_behind(self.target))
                self.u.SetWindowPos.assert_not_called()

    def test_restore_timeout_and_os_denial_are_bounded_and_not_retried(self):
        self._minimized()
        self.u.ShowWindowAsync.return_value = False
        self.assertFalse(windows.restore_behind(self.target))
        self.delay.assert_not_called()
        self.u.ShowWindowAsync.reset_mock()
        self.u.ShowWindowAsync.return_value = True
        self.assertFalse(windows.restore_behind(self.target))
        self.u.ShowWindowAsync.assert_called_once()
        self.assertLessEqual(sum(c.args[0] for c in self.delay.call_args_list), 0.15)
        self.u.SetWindowPos.assert_not_called()
        self.delay.side_effect = lambda delay: setattr(self.chat, "iconic", False)
        self.u.SetWindowPos.return_value = False
        self.assertFalse(windows.restore_behind(self.target))
        self.u.SetWindowPos.assert_called_once()

    def test_foreground_is_not_proof_of_keyboard_focus(self):
        for focus, active, flags in ((0, self.hwnd, 0), (self.app, self.hwnd, 0),
                                     (self.editor, self.app, 0), (self.editor, self.hwnd, 4)):
            self.focus, self.active, self.flags = focus, active, flags
            self.assertFalse(windows.paste_to_target(self.target))
        self.flags = 0
        self.pids[self.editor] += 1
        self.assertFalse(windows.paste_to_target(self.target))
        self.pids[self.editor] -= 1
        self.u.GetAsyncKeyState.return_value = -32768
        self.assertFalse(windows.paste_to_target(self.target))
        self.u.GetAsyncKeyState.return_value = 0
        self.u.GetGUIThreadInfo.side_effect = None
        self.u.GetGUIThreadInfo.return_value = 0
        self.assertFalse(windows.paste_to_target(self.target))
        self.u.SendInput.assert_not_called()

    def test_focus_denial_loss_and_target_change_during_activation(self):
        self.u.GetForegroundWindow.return_value = self.editor  # not our overlay
        self.assertFalse(windows.paste_to_target(self.target))
        self.u.SetForegroundWindow.assert_not_called()
        self.u.GetForegroundWindow.return_value = self.app
        self.u.SetForegroundWindow.return_value = 0
        self.assertFalse(windows.paste_to_target(self.target))
        self.u.SetForegroundWindow.return_value = 1  # claimed success, foreground still wrong
        self.assertFalse(windows.paste_to_target(self.target))
        self.u.GetForegroundWindow.side_effect = [self.hwnd, self.app]
        self.assertFalse(windows.paste_to_target(self.target))
        self.u.GetForegroundWindow.side_effect = [self.app]
        self.u.SetForegroundWindow.side_effect = lambda h: setattr(self.chat, "title", "小秋") or 1
        self.assertFalse(windows.paste_to_target(self.target))
        self.u.AttachThreadInput.assert_not_called()
        self.u.SendInput.assert_not_called()

    def test_verified_card_click_requests_focus_then_only_ctrl_v(self):
        self.u.GetForegroundWindow.side_effect = [self.app, self.hwnd]
        self.assertTrue(windows.paste_to_target(self.target))
        self.u.SetForegroundWindow.assert_called_once_with(self.hwnd)
        self.u.SendInput.assert_called_once()
        count, seq, size = self.u.SendInput.call_args.args
        self.assertEqual((count, size), (4, ctypes.sizeof(win.INPUT)))
        self.assertEqual([(x.type, x.union.ki.wVk, x.union.ki.dwFlags) for x in seq],
                         [(1, 17, 0), (1, 86, 0), (1, 86, 2), (1, 17, 2)])

    def test_clipboard_or_generation_change_during_activation_cancels_both_paths(self):
        for paste, target, title in (
            (windows.paste_to_target, self.target, self.target.title),
            (win.activate_and_paste, self.hwnd, "微信"),
        ):
            for change in ("clipboard_revision", "generation"):
                with self.subTest(path=paste.__name__, change=change):
                    self.chat.title = title
                    state = {"clipboard_revision": 12, "generation": 3}
                    expected = state.copy()
                    current = Mock(side_effect=lambda: state == expected)
                    self.u.GetForegroundWindow.return_value = self.app
                    self.delay.reset_mock()

                    def during_activation(seconds):
                        self.u.GetForegroundWindow.return_value = self.hwnd
                        state[change] += 1  # no real clipboard or message text

                    self.delay.side_effect = during_activation
                    self.assertFalse(paste(target, still_current=current))
                    self.delay.assert_called_once_with(0.05)
                    self.assertEqual(current.call_args_list, [call(), call()])
                    self.u.SendInput.assert_not_called()
        self.u.OpenClipboard.assert_not_called()
        self.u.GetClipboardData.assert_not_called()
        self.u.EnumWindows.assert_not_called()
        self.assertEqual({c.args[0] for c in self.u.GetWindowTextW.call_args_list}, {self.hwnd})

    def test_revoked_or_unavailable_ui_permission_never_activates_or_pastes(self):
        self.u.GetForegroundWindow.return_value = self.app
        self.assertFalse(windows.paste_to_target(self.target, lambda: False))
        self.assertFalse(windows.paste_to_target(self.target, Mock(side_effect=RuntimeError)))
        self.u.SetForegroundWindow.assert_not_called()
        self.u.GetForegroundWindow.return_value = self.editor  # unrelated foreground
        current = Mock(return_value=True)
        self.assertFalse(windows.paste_to_target(self.target, current))
        current.assert_not_called()
        self.u.SendInput.assert_not_called()

    def test_focus_is_rechecked_after_the_ui_callback_even_without_activation(self):
        def change_focus():
            self.focus = self.app
            return True

        self.assertFalse(windows.paste_to_target(self.target, still_current=change_focus))
        self.u.SendInput.assert_not_called()
        self.focus = self.editor
        self.assertTrue(windows.paste_to_target(self.target, lambda: True))
        self.u.SendInput.assert_called_once()
        self.delay.assert_not_called()

    def test_manual_mode_filters_spoofs_and_checks_focus_too(self):
        self.windows = {
            2: FakeWindow(title="微信", pid=402, exe="Other.exe"),
            3: FakeWindow(title="微信", cls="WeChatMainWndForPC", pid=403, exe="other.exe"),
            self.hwnd: FakeWindow(title="微信(2)"),
        }
        self.assertEqual(win.find_wechat_window().hwnd, self.hwnd)
        self.assertFalse(win.activate_and_paste(2))
        self.assertFalse(win.activate_and_paste(3))
        self.focus = 0
        self.assertFalse(win.activate_and_paste(self.hwnd))
        self.u.SendInput.assert_not_called()
        self.focus = self.hwnd
        self.assertTrue(win.activate_and_paste(self.hwnd))
        self.u.SendInput.return_value = 0
        self.assertFalse(win.activate_and_paste(self.hwnd))

    def test_existing_manual_hotkeys_only(self):
        self.u.RegisterHotKey.side_effect = [1, 0, 1]
        registered = win.register_global_hotkeys()
        self.assertEqual(self.u.RegisterHotKey.call_args_list, [
            call(None, 1, 0x4001, ord("G")), call(None, 2, 0x4001, ord("C")),
            call(None, 3, 0x4001, ord("H")),
        ])
        win.unregister_global_hotkeys(registered)
        self.assertEqual(self.u.UnregisterHotKey.call_args_list, [call(None, 1), call(None, 3)])


@unittest.skipUnless(win.IS_WINDOWS, "requires Win32")
class OwnHiddenWindowTests(unittest.TestCase):
    def _private_window(self, ex_style=0):
        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
            wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
        ]
        dll.CreateWindowExW.restype = wintypes.HWND
        dll.DestroyWindow.argtypes = [wintypes.HWND]
        dll.DestroyWindow.restype = wintypes.BOOL
        hwnd = dll.CreateWindowExW(
            ex_style, "STATIC", "  虚构对话 🌻  ", 0x80000000, 28, 36, 400, 450, None, None, None, None
        )
        self.assertTrue(hwnd)
        self.addCleanup(lambda: self.assertTrue(dll.DestroyWindow(hwnd)))
        self.assertEqual(win._window_pid(hwnd), os.getpid())
        return dll, hwnd

    def test_native_queries_on_a_private_never_shown_window(self):
        _, hwnd = self._private_window()
        self.assertGreater(win._process_identity(os.getpid())[1], 0)
        self.assertEqual(win.get_window_info(hwnd).title, "  虚构对话 🌻  ")
        self.assertTrue(windows.is_background_only(hwnd))
        self.assertIsNone(win.inspect_wechat_window(hwnd, main=False))

    def test_native_restore_on_own_transparent_window_in_another_input_queue(self):
        # Layered, mouse-transparent, no taskbar entry. Set alpha to zero before
        # displaying the test window. Never enumerate or activate other windows.
        dll, hwnd = self._private_window(0x80000 | 0x20 | 0x80)
        dll.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.BYTE, wintypes.DWORD]
        dll.SetLayeredWindowAttributes.restype = wintypes.BOOL
        dll.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        dll.ShowWindow.restype = wintypes.BOOL
        dll.GetActiveWindow.argtypes = []
        dll.GetActiveWindow.restype = wintypes.HWND
        dll.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
        ]
        dll.PeekMessageW.restype = wintypes.BOOL
        dll.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        dll.DispatchMessageW.restype = ctypes.c_ssize_t
        self.assertTrue(dll.SetLayeredWindowAttributes(hwnd, 0, 0, 2))
        active = dll.GetActiveWindow()
        original = win.get_window_info(hwnd)
        target = windows.ChatTarget(
            hwnd, os.getpid(), original.title, original.class_name, win._process_identity(os.getpid())[1]
        )
        dll.ShowWindow(hwnd, 7)  # SW_SHOWMINNOACTIVE
        self.assertTrue(win.user32.IsIconic(hwnd))

        def only_test_window(candidate):
            if candidate == target and win._window_pid(hwnd) == os.getpid():
                return win.get_window_info(hwnd)
            return None

        def pump():
            msg = wintypes.MSG()
            while dll.PeekMessageW(ctypes.byref(msg), hwnd, 0, 0, 1):
                dll.DispatchMessageW(ctypes.byref(msg))

        # Only the identity gate is substituted; placement and z-order calls are native.
        with patch.object(windows, "validate_target", side_effect=only_test_window), ThreadPoolExecutor(1) as pool:
            restored = pool.submit(windows.restore_behind, target)
            while not restored.done():
                pump()
                time.sleep(0.002)
            pump()
            self.assertTrue(restored.result())
        self.assertFalse(windows.is_background_only(hwnd))
        self.assertEqual(dll.GetActiveWindow(), active)
        actual = win.get_window_info(hwnd)
        self.assertEqual((actual.width, actual.height), (original.width, original.height))


if __name__ == "__main__":
    unittest.main()
