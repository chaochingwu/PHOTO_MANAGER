from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QFont, QPixmap
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton
from build_info import PRODUCT_NAME, VERSION, BUILD, BUILD_DATE, BUILD_COMMIT
from ui_theme import ASSETS

def create_about(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle('關於 ' + PRODUCT_NAME)
    dialog.setWindowIcon(QIcon(str(ASSETS / 'app.ico')))
    dialog.setMinimumWidth(380)
    dialog.setStyleSheet('QDialog { background: #20252C; color: #E8ECF0; } QLabel { color: #E8ECF0; background: transparent; } QPushButton { background: #3186d8; color: white; border: 0; border-radius: 6px; padding: 9px; } QPushButton:hover { background: #4297e8; }')
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(32, 18, 32, 22)
    layout.setSpacing(9)
    icon = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
    icon.setPixmap(QPixmap(str(ASSETS / 'prismora_dark.png')).scaled(126,114,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
    icon.setObjectName('brandLogo')
    layout.addWidget(icon)
    def label(text, name, size=None, bold=False):
        widget=QLabel(text, alignment=Qt.AlignmentFlag.AlignCenter)
        widget.setObjectName(name)
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        font=QFont(widget.font())
        if size: font.setPointSize(size)
        font.setBold(bold); widget.setFont(font);layout.addWidget(widget)
        return widget
    label(PRODUCT_NAME,'productName',21,True)
    label('PHOTO MANAGER','productDescription',10)
    label('Every Moment, Every Color.','brandSlogan',10)
    layout.addSpacing(6)
    label('V'+VERSION,'aboutVersion',12,True)
    label('Build '+BUILD,'aboutBuild',10)
    label('建置日期：'+BUILD_DATE,'aboutDate',10)
    label('Commit '+BUILD_COMMIT,'aboutCommit',9)
    label('Windows · Beta 候選版','aboutStatus',9).setStyleSheet('color: #B7BEC8;')
    ok=QPushButton('確定');ok.setDefault(True);ok.clicked.connect(dialog.accept);layout.addWidget(ok)
    return dialog
