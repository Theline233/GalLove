"""Windows integration: the only HWND read belongs to this test's own Qt app."""

from __future__ import annotations

import importlib.util
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context

from galgame_assistant.live.types import ChatLine, ReadUnavailable
from galgame_assistant.live.uia import HistoryVisible, UiaReader


def _fake_chat(pipe):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QAccessible
    from PySide6.QtWidgets import (
        QAccessibleWidget, QApplication, QLabel, QLineEdit, QListWidget,
        QPushButton, QScrollBar, QWidget,
    )

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    List = type("mmui::XRecyclerTableView", (QWidget,), {})
    Row = type("mmui::ChatTextItemView", (QWidget,), {})

    def factory(_, widget):
        if isinstance(widget, List):
            return QAccessibleWidget(widget, QAccessible.Role.List)
        if isinstance(widget, Row):
            return QAccessibleWidget(widget, QAccessible.Role.ListItem)

    QAccessible.installFactory(factory)
    flags = Qt.Tool | Qt.WindowDoesNotAcceptFocus | Qt.FramelessWindowHint
    window, cover = QWidget(None, flags), QWidget(None, flags)
    for widget in (window, cover):
        widget.setAttribute(Qt.WA_ShowWithoutActivating)
        widget.setGeometry(-8000, -8000, 640, 510)

    messages = List(window)
    messages.setObjectName("chat_message_list")
    messages.setAccessibleName("消息")
    messages.setGeometry(0, 40, 600, 360)
    scroll = QScrollBar(Qt.Vertical, messages)
    scroll.setGeometry(580, 0, 20, 340)
    scroll.setRange(0, 100)
    scroll.setValue(100)
    sessions = QListWidget(window)
    sessions.setAccessibleName("会话")
    sessions.addItem("不读取会话摘要")
    sessions.setGeometry(0, 0, 240, 35)
    editor = QLineEdit(window)
    editor.setGeometry(0, 405, 600, 60)
    editor.setText("这是一段未发送的草稿")

    def append(index, text, right=False):
        row = Row(messages)
        row.setGeometry(0, 10 + 65 * index, 580, 54)
        row.setAccessibleName(text)
        avatar = QPushButton("虚构头像", row)
        avatar.setObjectName("contact_avatar")
        avatar.setGeometry(536 if right else 12, 5, 36, 36)
        label = QLabel(text, row)
        label.setGeometry(350 if right else 65, 5, 165, 36)
        row.show()

    append(0, "假消息一")
    append(1, "假消息二", right=True)
    window.show()

    def command():
        if not pipe.poll():
            return
        action = pipe.recv()
        if action == "cover":
            cover.show()
            append(2, "遮挡后新增")
            pipe.send(cover.isVisible() and cover.geometry().contains(window.geometry()))
        elif action == "minimize":
            window.showMinimized()
            append(3, "最小化后新增")
            pipe.send(window.isMinimized())
        elif action == "hide":
            window.hide()
            append(4, "隐藏后新增")
            pipe.send(window.isHidden())
        elif action == "stall":
            pipe.send(True)
            # Stop dispatching UIA calls until the test releases this fake window.
            pipe.send(pipe.poll(5) and pipe.recv() == "resume")
        elif action in ("up", "bottom"):
            scroll.setValue(30 if action == "up" else 100)
            pipe.send(True)
        elif action == "quit":
            app.quit()

    timer = QTimer()
    timer.timeout.connect(command)
    timer.start(10)
    pipe.send(int(window.winId()))
    app.exec()


@unittest.skipUnless(os.name == "nt" and importlib.util.find_spec("comtypes"),
                     "requires Windows and comtypes")
class UiaNativeTests(unittest.TestCase):
    def test_only_bound_fake_window_background_updates_and_hang_recovery(self):
        ctx = get_context("spawn")
        pipe, child = ctx.Pipe()
        app = ctx.Process(target=_fake_chat, args=(child,), daemon=True)
        app.start()
        child.close()

        def change(action):
            pipe.send(action)
            self.assertTrue(pipe.poll(4) and pipe.recv(), action)

        def exercise(hwnd):
            reader = UiaReader(hwnd)
            baseline = (ChatLine("her", "假消息一"), ChatLine("me", "假消息二"))
            try:
                self.assertEqual(reader.read(), baseline)
                change("up")
                with self.assertRaises(HistoryVisible):
                    reader.read()
                change("bottom")
                change("cover")
                covered = baseline + (ChatLine("her", "遮挡后新增"),)
                self.assertEqual(reader.read(), covered)

                change("stall")
                reader._read_timeout = 0.10
                start = time.monotonic()
                with self.assertRaisesRegex(ReadUnavailable, "读屏超时"):
                    reader.read()
                self.assertLess(time.monotonic() - start, 1.0)
                self.assertIsNone(reader._process)
                change("resume")
                self.assertEqual(reader.read(), covered)
                reader._read_timeout = UiaReader._read_timeout

                change("minimize")
                minimized = covered + (ChatLine("her", "最小化后新增"),)
                self.assertEqual(reader.read(), minimized)
                change("hide")
                # Qt may remove the entire subtree when hidden; never reuse old lines.
                try:
                    hidden = reader.read()
                except ReadUnavailable:
                    pass
                else:
                    self.assertEqual(hidden, minimized + (ChatLine("her", "隐藏后新增"),))
            finally:
                reader.close()
            reader.close()
            with self.assertRaises(ReadUnavailable):
                reader.read()

        try:
            self.assertTrue(pipe.poll(8))
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(exercise, pipe.recv()).result(timeout=25)
        finally:
            if app.is_alive():
                pipe.send("quit")
                app.join(1)
            if app.is_alive():
                app.terminate()
                app.join(1)
            pipe.close()
            app.close()
