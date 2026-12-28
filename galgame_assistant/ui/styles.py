from __future__ import annotations

GALGAME_QSS = """
* {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    color: #f4f6ff;
}

QFrame#overlayContainer {
    background-color: rgba(20, 22, 36, 235);
    border: 1px solid rgba(255, 126, 182, 115);
    border-radius: 16px;
}

QFrame#headerBar {
    background-color: rgba(30, 33, 54, 210);
    border-top-left-radius: 15px;
    border-top-right-radius: 15px;
    border-bottom: 1px solid rgba(255, 255, 255, 22);
}

QLabel#brandLabel {
    color: #ff99c8;
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 0.5px;
}

QLabel#statusPill {
    background-color: rgba(126, 231, 255, 30);
    color: #7ee7ff;
    border: 1px solid rgba(126, 231, 255, 80);
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 11px;
}

QPushButton#iconBtn {
    background-color: rgba(255, 255, 255, 16);
    border: 1px solid rgba(255, 255, 255, 26);
    border-radius: 8px;
    padding: 4px 8px;
    font-size: 11px;
    color: #e8ebff;
}

QPushButton#iconBtn:hover {
    background-color: rgba(255, 126, 182, 55);
    border-color: rgba(255, 126, 182, 160);
    color: #ffffff;
}

QPushButton#iconBtn:pressed {
    background-color: rgba(255, 126, 182, 95);
}

QPushButton#accentBtn {
    background-color: #ff6ea8;
    border: none;
    border-radius: 8px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
    color: #161423;
}

QPushButton#accentBtn:hover {
    background-color: #ff8cbe;
}

QPushButton#accentBtn:disabled {
    background-color: rgba(255, 126, 182, 70);
    color: rgba(255, 255, 255, 140);
}

QFrame#moodBanner {
    background-color: rgba(34, 38, 62, 195);
    border: 1px solid rgba(126, 231, 255, 55);
    border-radius: 10px;
}

QLabel#moodBadge {
    background-color: rgba(255, 126, 182, 42);
    color: #ffb3d4;
    border: 1px solid rgba(255, 126, 182, 120);
    border-radius: 8px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#subtextLabel {
    color: #d8deff;
    font-size: 12px;
}

QLabel#detectedLabel {
    color: #9ba5c9;
    font-size: 11px;
}

QProgressBar#dangerBar {
    background-color: rgba(255, 255, 255, 22);
    border: none;
    border-radius: 4px;
    height: 7px;
    text-align: center;
}

QProgressBar#dangerBar::chunk {
    border-radius: 4px;
    background-color: #4be39b;
}

QFrame#optionCard {
    background-color: rgba(36, 40, 66, 205);
    border: 1px solid rgba(255, 255, 255, 34);
    border-radius: 11px;
}

QFrame#optionCard:hover {
    background-color: rgba(54, 48, 88, 235);
    border: 1px solid #ff7eb6;
}

QFrame#optionCard[risk="high"] {
    background-color: rgba(62, 30, 40, 175);
    border: 1px solid rgba(255, 107, 107, 95);
}

QFrame#optionCard[risk="high"]:hover {
    background-color: rgba(84, 34, 48, 225);
    border: 1px solid #ff6b6b;
}

QLabel#indexBadge {
    background-color: rgba(126, 231, 255, 35);
    color: #7ee7ff;
    border-radius: 6px;
    font-size: 11px;
    font-weight: 700;
    padding: 1px 6px;
}

QLabel#styleLabel {
    color: #ffd6e8;
    font-size: 12px;
    font-weight: 600;
}

QLabel#replyLabel {
    color: #ffffff;
    font-size: 13px;
    font-weight: 500;
}

QLabel#reasonLabel {
    color: #9da8cd;
    font-size: 11px;
}

QLineEdit, QTextEdit, QPlainTextEdit, QComboBox {
    background-color: rgba(16, 18, 30, 225);
    border: 1px solid rgba(255, 255, 255, 42);
    border-radius: 8px;
    padding: 5px 8px;
    font-size: 12px;
    color: #f4f6ff;
    selection-background-color: #ff6ea8;
}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border-color: #ff7eb6;
}

QComboBox QAbstractItemView {
    background-color: #1c1f33;
    border: 1px solid rgba(255, 126, 182, 120);
    selection-background-color: rgba(255, 126, 182, 85);
}

QDialog {
    background-color: #181a2b;
}

QTabWidget::pane {
    border: 1px solid rgba(255, 255, 255, 26);
    border-radius: 10px;
    background-color: rgba(26, 29, 48, 220);
    padding: 6px;
}

QTabBar::tab {
    background-color: rgba(255, 255, 255, 12);
    color: #b8c2e0;
    padding: 7px 14px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-size: 12px;
}

QTabBar::tab:selected {
    background-color: rgba(255, 126, 182, 55);
    color: #ffffff;
    font-weight: 600;
}

QListWidget, QTableWidget {
    background-color: rgba(16, 18, 30, 220);
    border: 1px solid rgba(255, 255, 255, 28);
    border-radius: 8px;
    padding: 4px;
}

QListWidget::item {
    padding: 6px 8px;
    border-radius: 6px;
}

QListWidget::item:selected {
    background-color: rgba(255, 126, 182, 55);
}

QLabel#footerStatus {
    color: #a9b5dc;
    font-size: 11px;
}

QPushButton#fbBtn {
    background-color: rgba(255, 255, 255, 16);
    border: 1px solid rgba(255, 255, 255, 32);
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 11px;
}

QPushButton#fbBtn:hover {
    background-color: rgba(126, 231, 255, 48);
    border-color: #7ee7ff;
}
"""
