APP_STYLESHEET = """
QMainWindow, QWidget {
    background: #f7f8fb;
    color: #172033;
    font-family: "Segoe UI";
    font-size: 10pt;
}

QLabel {
    background: transparent;
}

QFrame#TopBar {
    background: #182235;
    color: #ffffff;
    border-radius: 8px;
}

QFrame#TopBar QLabel {
    background: transparent;
    color: #ffffff;
}

QLabel#AppTitle {
    color: #ffffff;
    font-size: 13pt;
    font-weight: 700;
}

QFrame#StatusBar {
    background: #ffffff;
    border: 1px solid #d8deea;
    border-radius: 6px;
}

QLineEdit, QComboBox, QSpinBox {
    background: #ffffff;
    border: 1px solid #d8deea;
    border-radius: 6px;
    padding: 7px 9px;
    min-height: 22px;
}

QPushButton {
    background: #2357d8;
    color: #ffffff;
    border: 0;
    border-radius: 6px;
    padding: 8px 12px;
    font-weight: 600;
}

QPushButton:hover {
    background: #1d49b8;
}

QPushButton:disabled {
    background: #aeb8ca;
}

QPushButton#SecondaryButton {
    background: #e8ecf5;
    color: #182235;
}

QPushButton#SecondaryButton:hover {
    background: #dbe2ef;
}

QTableWidget {
    background: #ffffff;
    alternate-background-color: #f4f6fa;
    border: 1px solid #d8deea;
    border-radius: 8px;
    gridline-color: #edf0f6;
    selection-background-color: #dce7ff;
    selection-color: #172033;
}

QHeaderView::section {
    background: #eef2f8;
    color: #526074;
    border: 0;
    border-bottom: 1px solid #d8deea;
    padding: 8px;
    font-weight: 700;
}

QTabWidget::pane {
    border: 1px solid #d8deea;
    background: #ffffff;
    border-radius: 8px;
}

QTabBar::tab {
    padding: 9px 14px;
    color: #526074;
}

QTabBar::tab:selected {
    color: #172033;
    font-weight: 700;
}

QTextEdit {
    background: #101827;
    color: #d7e1f5;
    border: 1px solid #24314a;
    border-radius: 8px;
    padding: 10px;
    font-family: Consolas;
}
"""

