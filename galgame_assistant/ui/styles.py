from __future__ import annotations

GALGAME_QSS = """
* {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Segoe UI Emoji", sans-serif;
    color: #f4f6ff;
    font-size: 13px;
}

QFrame#overlayContainer {
    background-color: rgba(22, 24, 39, 247);
    border: 1px solid #53445f;
    border-radius: 16px;
}

QFrame#headerBar {
    background-color: #202339;
    border-top-left-radius: 15px;
    border-top-right-radius: 15px;
    border-bottom: 1px solid rgba(255, 255, 255, 22);
}

QLabel#brandLabel {
    color: #ff9fc5;
    font-size: 17px;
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
    padding: 5px 8px;
    font-size: 12px;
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

QPushButton#iconBtn:disabled {
    color: #747b98;
    border-color: transparent;
}

QPushButton#accentBtn {
    background-color: #ff6ea8;
    border: none;
    border-radius: 8px;
    padding: 7px 13px;
    font-size: 13px;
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

QFrame#liveBar {
    border: none;
    background: transparent;
}

QLabel#watchName {
    color: #fff4fa;
    font-size: 14px;
    font-weight: 600;
}

QLabel#watchNote, QLabel#bindHelp {
    color: #c4cbe8;
    font-size: 12px;
}

QLabel#bindTitle {
    font-size: 18px;
    font-weight: 700;
}

QLabel#privacyNote {
    color: #c7d4f4;
    background: #242941;
    padding: 10px;
    border-radius: 8px;
    font-size: 12px;
}

QListWidget#targetList::item {
    padding: 8px 10px;
}

QListWidget#targetList::item:disabled {
    color: #b0bad8;
}

QListWidget#targetList::item:selected {
    background: #55354e;
    color: #ffe2ef;
}

QScrollArea#optionsArea, QScrollArea#optionsArea > QWidget > QWidget,
QWidget#optionsBody {
    border: none;
    background: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 9px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #555e81;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}

QFrame#moodBanner {
    background-color: #252940;
    border: none;
    border-radius: 8px;
}

QLabel#moodBadge {
    background-color: #473046;
    color: #ffb2d1;
    border-radius: 6px;
    padding: 3px 8px;
    font-size: 12px;
    font-weight: 600;
}

QLabel#dangerLabel {
    color: #bbc3de;
    font-size: 12px;
}

QLabel#subtextLabel {
    color: #c4cde9;
    font-size: 13px;
}

QLabel#detectedLabel {
    color: #f2f4ff;
    font-size: 13px;
    font-weight: 600;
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
    background-color: #24283e;
    border: 1px solid #3e445e;
    border-radius: 11px;
}
QFrame#optionCard:hover, QFrame#optionCard:focus {
    background-color: #332f50;
    border-color: #d89abb;
}
QFrame#optionCard[chosen="true"] {
    background-color: #3b2c46;
    border-color: #ff81b6;
}
QFrame#optionCard[risk="high"] {
    background-color: #36232f;
    border-color: #764051;
}
QFrame#optionCard[risk="high"]:hover, QFrame#optionCard[risk="high"][chosen="true"] {
    background-color: #4b2937;
    border-color: #fa8896;
}

QLabel#indexBadge {
    background-color: #483148;
    color: #ffadd2;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 700;
    padding: 2px 6px;
}
QLabel#indexBadge[branch="2"] {
    background-color: #303f5d;
    color: #9fd8ff;
}
QLabel#indexBadge[branch="3"] {
    background-color: #3e365c;
    color: #c8b4ff;
}
QLabel#indexBadge[branch="4"] {
    background-color: #494035;
    color: #ffd392;
}
QLabel#styleLabel {
    color: #e4e6fa;
    font-size: 13px;
    font-weight: 600;
}
QLabel#deltaLabel {
    border-radius: 6px;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 6px;
    color: #cad1e8;
    background: #353a52;
}
QLabel#deltaLabel[tone="positive"] {
    color: #73edbd;
    background: #1e403f;
}
QLabel#deltaLabel[tone="negative"] {
    color: #ffa0a9;
    background: #5b2b3a;
}
QLabel#replyLabel {
    color: #ffffff;
    font-size: 15px;
    font-weight: 500;
}
QLabel#reasonLabel {
    color: #acb7d9;
    font-size: 12px;
}
QPushButton#foldBtn {
    color: #bdc7e8;
    font-size: 12px;
    border: none;
    background: transparent;
    padding: 2px 4px;
}
QPushButton#foldBtn:hover {color: #ffadd2;}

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

QMenu {
    background-color: #202339;
    border: 1px solid #424967;
    padding: 5px;
}

QMenu::item {
    padding: 6px 16px;
    border-radius: 5px;
}

QMenu::item:disabled {
    color: #888ea9;
}

QMenu::item:selected {
    background-color: #464367;
}

QMenu::separator {
    height: 1px;
    margin: 5px 7px;
    background-color: #404663;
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
    color: #b6bfde;
    font-size: 12px;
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
