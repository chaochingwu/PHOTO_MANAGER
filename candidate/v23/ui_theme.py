"""Compact neutral-grey R04 desktop styling. No external icon dependency."""
from pathlib import Path
ASSETS=Path(__file__).parent/'assets'
def stylesheet():
    def arrow(n): return (ASSETS/(n+'.svg')).as_posix()
    return '''
QWidget { background:#303030; color:#d4d4d4; font-size:13px; }
QMainWindow, QMenuBar {background:#292929;}
QWidget#titleStrip {background:#292929;border-bottom:1px solid #494949;}
QMenuBar {background:#292929; spacing:3px;}
QToolButton#windowClose:hover {background:#a52e36;color:white;}
QMenuBar::item {padding:4px 10px; margin:0;}
QMenu {background:#353535; border:1px solid #626262; padding:3px;}
QMenu::item {padding:4px 20px 4px 24px;}
QMenu::separator {height:1px; background:#505050; margin:3px 6px;}
QMenuBar::item:selected,QMenu::item:selected {background:#484848;}
QToolBar {background:#333333; border:0; border-bottom:1px solid #494949; spacing:2px; padding:3px;}
QToolBar::separator {background:#515151;width:1px;margin:5px 3px;}
QToolButton {background:transparent;border:1px solid transparent;border-radius:3px;padding:3px;}
QToolButton:hover,QPushButton:hover {background:#454545;border-color:#595959;}
QPushButton {background:#383838;border:1px solid #505050;border-radius:3px;padding:4px 7px;}
QPushButton:disabled,QToolButton:disabled {color:#777;}
QLineEdit,QPlainTextEdit,QListWidget,QTreeView,QTableWidget,QTableView {background:#242424;selection-background-color:#315a80;border:1px solid #484848;border-radius:2px;}
QHeaderView::section {background:#383838;color:#e0e0e0;border:0;border-right:1px solid #505050;padding:4px;}
QTableView {alternate-background-color:#2a2a2a;gridline-color:#424242;}
QLineEdit {padding:4px;}
QLineEdit:focus {border-color:#4688cf;}
QCheckBox {spacing:7px;}
QCheckBox::indicator, QAbstractItemView::indicator {width:20px;height:20px;border:1px solid #bfc5cc;border-radius:2px;background:#242424;}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {background:#356ba5;border-color:#80add9;image:url("%s");}
QCheckBox::indicator:hover,QCheckBox::indicator:focus {border:1px solid #79b6ff;}
QCheckBox::indicator:disabled,QAbstractItemView::indicator:disabled {border-color:#666;background:#353535;}
QCheckBox:disabled {color:#888;}
QFrame#panel {border:1px solid #4b4b4b;background:#303030;}
QLabel#panelTitle {background:#383838;border-bottom:1px solid #4b4b4b;padding:5px;}
QSplitter::handle {background:#292929;width:6px;height:6px;}
QSplitter::handle:hover {background:#555;}
QTabWidget::pane {border:1px solid #4b4b4b;}
QTabBar::tab {background:#303030;border:1px solid #484848;padding:4px 7px;}
QTabBar::tab:selected {background:#414141;}
QScrollBar:vertical {background:#292929;width:12px;margin:12px 0;}
QScrollBar:horizontal {background:#292929;height:12px;margin:0 12px;}
QScrollBar::handle:vertical {background:#666;min-height:24px;border-radius:5px;margin:0 1px;}
QScrollBar::handle:horizontal {background:#666;min-width:24px;border-radius:5px;margin:1px 0;}
QScrollBar::handle:hover {background:#888;}
QScrollBar::handle:pressed {background:#aaa;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QScrollBar::sub-line:vertical {background:#292929;border:0;height:12px;subcontrol-position:top;subcontrol-origin:margin;}
QScrollBar::add-line:vertical {background:#292929;border:0;height:12px;subcontrol-position:bottom;subcontrol-origin:margin;}
QScrollBar::sub-line:horizontal {background:#292929;border:0;width:12px;subcontrol-position:left;subcontrol-origin:margin;}
QScrollBar::add-line:horizontal {background:#292929;border:0;width:12px;subcontrol-position:right;subcontrol-origin:margin;}
QScrollBar::up-arrow:vertical {image:url("%s");width:7px;height:7px;}
QScrollBar::down-arrow:vertical {image:url("%s");width:7px;height:7px;}
QScrollBar::left-arrow:horizontal {image:url("%s");width:7px;height:7px;}
QScrollBar::right-arrow:horizontal {image:url("%s");width:7px;height:7px;}
''' % (arrow('check'),*tuple(arrow(n) for n in ('up','down','left','right')))
