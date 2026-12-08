"""Apply the About/version change to the verified Patch01 source tree."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os, sys

root = Path(sys.argv[1]) / 'v23'
main = root / 'main.py'
source = main.read_text(encoding='utf-8')
version = '2.3 Beta 10 R14 Patch02'
run = os.environ.get('GITHUB_RUN_NUMBER')
attempt = os.environ.get('GITHUB_RUN_ATTEMPT', '1')
build = f'{run}.{attempt}' if run else '開發版'
date = datetime.now(timezone(timedelta(hours=8))).strftime('%Y/%m/%d') if run else '尚未建置'
(root / 'build_info.py').write_text(f'VERSION = {version!r}\nBUILD = {build!r}\nBUILD_DATE = {date!r}\n', encoding='utf-8')
(root / 'about_dialog.py').write_text('''from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QFont
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton
from build_info import VERSION, BUILD, BUILD_DATE
from ui_theme import ASSETS


def create_about(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle('關於 PHOTO_MANAGER')
    dialog.setWindowIcon(QIcon(str(ASSETS / 'app.ico')))
    dialog.setMinimumWidth(340)
    dialog.setStyleSheet('QDialog { background: #191b1d; color: #f3f3f3; } QLabel { color: #f3f3f3; background: transparent; } QPushButton { background: #3186d8; color: white; border: 0; border-radius: 6px; padding: 9px; } QPushButton:hover { background: #4297e8; }')
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(32, 26, 32, 22)
    layout.setSpacing(12)
    icon = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
    icon.setPixmap(QIcon(str(ASSETS / 'app.ico')).pixmap(88, 88))
    layout.addWidget(icon)
    def label(text, name, size=None, bold=False):
        widget = QLabel(text, alignment=Qt.AlignmentFlag.AlignCenter)
        widget.setObjectName(name)
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        font = QFont(widget.font())
        if size: font.setPointSize(size)
        font.setBold(bold)
        widget.setFont(font)
        layout.addWidget(widget)
        return widget
    label('PHOTO_MANAGER', 'productName', 20, True)
    label('照片瀏覽與管理工具', 'productDescription', 11)
    layout.addSpacing(10)
    label('V' + VERSION, 'aboutVersion', 12, True)
    label('Build ' + BUILD, 'aboutBuild', 10)
    label('建置日期：' + BUILD_DATE, 'aboutDate', 10)
    layout.addSpacing(12)
    ok = QPushButton('確定')
    ok.setDefault(True)
    ok.clicked.connect(dialog.accept)
    layout.addWidget(ok)
    label('Windows · Beta 候選版', 'aboutStatus', 9).setStyleSheet('color: #a4a4a4;')
    return dialog
''', encoding='utf-8')

def replace_once(old, new):
    global source
    assert source.count(old) == 1, f'Expected exactly one match: {old[:75]}'
    source = source.replace(old, new, 1)

replace_once('from ui_theme import stylesheet,ASSETS', 'from ui_theme import stylesheet,ASSETS\nfrom build_info import VERSION, BUILD, BUILD_DATE\nfrom about_dialog import create_about')
replace_once("self.setWindowTitle('PHOTO MANAGER V2.3 Beta 10 R14｜功能候選版')", "self.setWindowTitle(f'PHOTO MANAGER V{VERSION}｜功能候選版')")
replace_once("('Beta 限制',self.about,None)", "('關於 PHOTO_MANAGER',self.about,None),('Beta 限制',self.beta_limits,None)")
replace_once('    def about(self): QMessageBox.information', '    def about(self): create_about(self).exec()\n    def beta_limits(self): QMessageBox.information')
replace_once("app.setApplicationName('PHOTO_MANAGER_V23');", "app.setApplicationName('PHOTO_MANAGER_V23');app.setApplicationVersion(VERSION);")
replace_once('            assert w.info_tabs.count()==4;', '''            about = create_about(w)
            about.show(); app.processEvents()
            assert about.findChild(QLabel, 'aboutVersion').text() == 'V' + app.applicationVersion()
            assert about.findChild(QLabel, 'aboutBuild').text() == 'Build ' + BUILD
            assert about.findChild(QLabel, 'aboutDate').text() == '建置日期：' + BUILD_DATE
            assert BUILD != '開發版' and BUILD_DATE != '尚未建置', 'Candidate build metadata missing'
            assert about.grab().save(str(Path(os.environ.get('PM_QA_OUTPUT',d)) / 'about.png'))
            about.accept()
            assert w.info_tabs.count()==4;''')
compile(source, str(main), 'exec')
main.write_text(source, encoding='utf-8')
print(f'About applied: V{version}, Build {build}, {date}')
