"""Windows native recycle-only backend; never falls back to permanent deletion."""
import os
from pathlib import Path

def recycle_only(path):
    if os.name != 'nt':raise OSError('僅支援 Windows 資源回收筒')
    from PySide6.QtCore import QFile
    if hasattr(QFile,'supportsMoveToTrash') and not QFile.supportsMoveToTrash():raise OSError('系統不支援資源回收筒')
    f=QFile(str(path))
    if not f.moveToTrash():raise OSError(f.errorString())
    if Path(path).exists():raise OSError('來源仍存在，無法確認回收成功')
