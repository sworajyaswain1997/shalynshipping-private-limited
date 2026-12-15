"""Navy/white maritime theme."""

from PySide6.QtWidgets import QApplication

NAVY = "#0B2545"
NAVY_LIGHT = "#13315C"
NAVY_ACCENT = "#1F4E8C"
SKY = "#8DA9C4"
BG = "#F4F6FA"
WHITE = "#FFFFFF"
TEXT = "#1B2430"
MUTED = "#5B6B7F"
BORDER = "#D9E0EA"

STATUS_COLOURS = {
    "GREEN": ("#1E7B4A", "#E3F4EA"),
    "YELLOW": ("#8A6100", "#FFF4D6"),
    "RED": ("#B42318", "#FDE7E5"),
    "NEUTRAL": ("#3A4A5F", "#E8EDF4"),
}

STYLESHEET = f"""
QWidget {{ color: {TEXT}; font-size: 13px; }}
QMainWindow, #ContentArea {{ background: {BG}; }}

#Sidebar {{ background: {NAVY}; }}
#SidebarTitle {{ color: {WHITE}; font-size: 18px; font-weight: 700; padding: 22px 18px 2px 18px; }}
#SidebarSubtitle {{ color: {SKY}; font-size: 11px; padding: 0 18px 18px 18px; }}
#SidebarFooter {{ color: {SKY}; font-size: 11px; padding: 12px 18px; }}
#NavList {{ background: transparent; border: none; outline: none; }}
QSpinBox {{ min-height: 26px; }}
#NavList::item {{ color: #D6E2F0; padding: 11px 18px; border-left: 3px solid transparent; }}
#NavList::item:hover {{ background: {NAVY_LIGHT}; }}
#NavList::item:selected {{ background: {NAVY_LIGHT}; color: {WHITE};
                          border-left: 3px solid {SKY}; font-weight: 600; }}

#PageTitle {{ font-size: 22px; font-weight: 700; color: {NAVY}; }}
#PageSubtitle {{ color: {MUTED}; }}
#SectionTitle {{ font-size: 15px; font-weight: 600; color: {NAVY}; }}

#Card, #Panel {{ background: {WHITE}; border: 1px solid {BORDER}; border-radius: 8px; }}
#CardValue {{ font-size: 28px; font-weight: 700; color: {NAVY}; }}
#CardLabel {{ color: {MUTED}; font-size: 12px; }}
#CardHint {{ color: {MUTED}; font-size: 11px; }}

#NotOperationalBanner {{ background: #FFF4D6; border: 1px solid #F0D58A; border-radius: 6px;
                         color: #6B4B00; padding: 10px 12px; font-weight: 600; }}

QPushButton {{ background: {WHITE}; border: 1px solid {BORDER}; border-radius: 6px;
               padding: 7px 14px; color: {NAVY}; }}
QPushButton:hover {{ border-color: {NAVY_ACCENT}; }}
QPushButton:disabled {{ color: #9AA6B5; }}
QPushButton#PrimaryButton {{ background: {NAVY_ACCENT}; color: {WHITE}; border: none; font-weight: 600; }}
QPushButton#PrimaryButton:hover {{ background: {NAVY_LIGHT}; }}

QLineEdit {{ background: {WHITE}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 8px; }}
QLineEdit:focus {{ border-color: {NAVY_ACCENT}; }}

QLineEdit[invalid="true"], QPlainTextEdit[invalid="true"], QComboBox[invalid="true"] {{
    border: 1px solid #B42318; background: #FDE7E5; }}
QPlainTextEdit, QComboBox {{ background: {WHITE}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 6px; }}
QLineEdit[readOnly="true"] {{ background: #F7F9FC; }}
QGroupBox {{ font-weight: 600; color: {NAVY}; border: 1px solid {BORDER}; border-radius: 6px;
             margin-top: 12px; padding: 12px 8px 6px 8px; background: {WHITE}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; background: {WHITE}; padding: 10px; }}
QTabBar::tab {{ background: #E8EDF4; color: {NAVY}; padding: 8px 18px; border-top-left-radius: 6px;
                border-top-right-radius: 6px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {WHITE}; font-weight: 600; }}

QTableWidget {{ background: {WHITE}; border: 1px solid {BORDER}; border-radius: 6px;
                gridline-color: #EEF1F6; selection-background-color: #DCE7F5; selection-color: {TEXT}; }}
QHeaderView::section {{ background: #EEF2F8; color: {NAVY}; font-weight: 600; border: none;
                        border-bottom: 1px solid {BORDER}; padding: 6px 8px; }}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
