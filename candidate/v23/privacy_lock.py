"""
PHOTO_MANAGER V2.3 Beta 10 — 密碼鎖模組 (privacy_lock.py)
獨立模組架構（不修改既有 main.py）。

功能支援：
- 啟用及停用密碼鎖
- 啟動時密碼驗證
- 立即鎖定
- 閒置自動鎖定
- 變更密碼
- 密碼加鹽雜湊（PBKDF2-HMAC-SHA256）及安全驗證（hmac.compare_digest）
- 鎖定時隱藏所有照片及預覽視窗
- 解除鎖定後恢復原工作狀態
- 防止 ESC 或關閉鎖定視窗繞過驗證
- 僅為應用程式鎖定，絕不加密原始照片檔案
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, asdict, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

try:
    from PySide6.QtCore import Qt, QTimer, QObject, QEvent
    from PySide6.QtWidgets import (
        QApplication,
        QDialog,
        QInputDialog,
        QLabel,
        QLineEdit,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )
    HAS_PYSIDE6 = True
except ImportError:
    HAS_PYSIDE6 = False


def hash_password_pbkdf2(password: str, salt_hex: Optional[str] = None, iterations: int = 200_000) -> Dict[str, Any]:
    """使用隨機鹽值與 PBKDF2-HMAC-SHA256 產生密碼雜湊。"""
    if not isinstance(password, str) or len(password) < 4:
        raise ValueError("密碼長度至少需 4 個字元")
    salt_bytes = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, iterations)
    return {
        "algorithm": "pbkdf2_hmac_sha256",
        "iterations": iterations,
        "salt_hex": salt_bytes.hex(),
        "hash_hex": digest.hex(),
    }


def valid_record(record):
    try:
        return (isinstance(record, dict) and record.get('algorithm') == 'pbkdf2_hmac_sha256'
                and type(record.get('iterations')) is int and 100_000 <= record['iterations'] <= 2_000_000
                and len(bytes.fromhex(record['salt_hex'])) == 16 and len(bytes.fromhex(record['hash_hex'])) == 32)
    except (KeyError, TypeError, ValueError):
        return False


def verify_password_pbkdf2(password: str, record: Dict[str, Any]) -> bool:
    if not isinstance(password, str) or not valid_record(record):
        return False
    computed = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(record['salt_hex']), record['iterations']).hex()
    return hmac.compare_digest(computed, record['hash_hex'])


@dataclass
class LockStateConfig:
    enabled: bool = False
    require_on_startup: bool = True
    idle_timeout_sec: int = 300
    locked: bool = False
    password_record: Optional[Dict[str, Any]] = None
    last_activity_ts: float = 0.0
    workspace_snapshot: Dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.workspace_snapshot is None:
            self.workspace_snapshot = {}
        if self.last_activity_ts <= 0.0:
            self.last_activity_ts = time.monotonic()

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class PrivacyLockManager:
    """
    獨立應用程式密碼鎖控制器（不加密任何原始照片檔案）。
    負責鎖定狀態、閒置計時、密碼變更、視窗隱藏與恢復工作狀態。
    """

    def __init__(
        self,
        config_path: Optional[Path] = None,
        on_lock_state_changed: Optional[Callable[[bool, Dict[str, Any]], None]] = None,
    ) -> None:
        self.config_path = Path(config_path or (Path.home() / ".photo_manager_v23_privacy_lock.json"))
        self.on_lock_state_changed = on_lock_state_changed
        self._protected_widgets: List[Any] = []
        self._hidden_widget_states: Dict[int, bool] = {}
        self.state = LockStateConfig()
        if self.config_path.exists():
            self._load_config()

    def _load_config(self) -> None:
        try:
            raw = json.loads(self.config_path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict) or type(raw.get('enabled')) is not bool:
                raise ValueError('格式錯誤')
            timeout = raw.get('idle_timeout_sec', 300)
            if type(timeout) is not int or not 5 <= timeout <= 86400:
                raise ValueError('閒置時間錯誤')
            if raw['enabled'] and not valid_record(raw.get('password_record')):
                raise ValueError('密碼紀錄錯誤')
            # Enabled always requires authentication before the browser is constructed.
            self.state = LockStateConfig(enabled=raw['enabled'], require_on_startup=True,
                idle_timeout_sec=timeout, locked=raw['enabled'], password_record=raw.get('password_record'))
        except (OSError, ValueError, TypeError) as exc:
            raise ValueError('密碼鎖設定無法讀取；為保護隱私已停止啟動。請先備份設定檔並聯繫支援。') from exc

    def _commit_config(self, proposed):
        from naming import write_naming_json
        write_naming_json(self.config_path, {key: getattr(proposed, key) for key in
            ('enabled', 'require_on_startup', 'idle_timeout_sec', 'password_record')})
        self.state = proposed

    def register_protected_windows(self, widgets: List[Any]) -> None:
        """註冊鎖定時需要隱藏的照片視窗與預覽視窗。"""
        self._protected_widgets = list(widgets)

    def enable_lock(self, password: str, idle_timeout_sec: int = 300, require_on_startup: bool = True) -> None:
        if self.state.enabled: raise ValueError('請使用變更密碼')
        self._commit_config(replace(self.state, password_record=hash_password_pbkdf2(password),
            enabled=True, require_on_startup=True, idle_timeout_sec=max(5, min(86400, int(idle_timeout_sec))), last_activity_ts=time.monotonic()))

    def disable_lock(self, current_password: str) -> bool:
        if not self.state.enabled: return True
        if self.state.locked or not verify_password_pbkdf2(current_password, self.state.password_record or {}): return False
        self._commit_config(replace(self.state, enabled=False, locked=False, password_record=None))
        return True

    def change_password(self, old_password: str, new_password: str) -> bool:
        if not self.state.enabled or self.state.locked or not verify_password_pbkdf2(old_password, self.state.password_record or {}): return False
        self._commit_config(replace(self.state, password_record=hash_password_pbkdf2(new_password)))
        return True

    def record_activity(self, now_ts: Optional[float] = None) -> None:
        self.state.last_activity_ts = float(now_ts if now_ts is not None else time.monotonic())

    def check_idle_and_lock(self, now_ts: Optional[float] = None) -> bool:
        """若啟用密碼鎖且超過閒置秒數，自動觸發鎖定並回傳 True。"""
        if not self.state.enabled or self.state.locked:
            return self.state.locked
        current = float(now_ts if now_ts is not None else time.monotonic())
        if (current - self.state.last_activity_ts) >= self.state.idle_timeout_sec:
            self.lock_now()
            return True
        return False

    def lock_now(self, workspace_snapshot: Optional[Dict[str, Any]] = None) -> None:
        """立即鎖定：保存工作狀態、隱藏所有照片與預覽視窗。"""
        if not self.state.enabled or self.state.locked: return
        if workspace_snapshot is not None:
            self.state.workspace_snapshot = dict(workspace_snapshot)
        self.state.locked = True
        self._hidden_widget_states.clear()
        for w in self._protected_widgets:
            try:
                was_vis = bool(w.isVisible()) if hasattr(w, "isVisible") else True
                self._hidden_widget_states[id(w)] = was_vis
                if hasattr(w, "hide"):
                    w.hide()
            except Exception:
                pass
        if self.on_lock_state_changed is not None:
            self.on_lock_state_changed(True, dict(self.state.workspace_snapshot))

    def unlock(self, password: str) -> bool:
        """驗證密碼；成功後解除鎖定、恢復照片與預覽視窗及原工作狀態。"""
        if not self.state.enabled or not verify_password_pbkdf2(password, self.state.password_record or {}):
            return False
        self.state.locked = False
        self.state.last_activity_ts = time.monotonic()
        for w in self._protected_widgets:
            try:
                should_show = self._hidden_widget_states.get(id(w), True)
                if should_show and hasattr(w, "show"):
                    w.show()
            except Exception:
                pass
        self._hidden_widget_states.clear()
        self._protected_widgets.clear()
        if self.on_lock_state_changed is not None:
            self.on_lock_state_changed(False, dict(self.state.workspace_snapshot))
        return True

    def should_prompt_on_startup(self) -> bool:
        return bool(self.state.enabled and self.state.require_on_startup)


if HAS_PYSIDE6:

    class NonBypassableLockDialog(QDialog):
        """
        防繞過鎖定對話框：
        - 攔截 ESC 鍵與視窗關閉事件（closeEvent），未通過密碼驗證前絕不關閉。
        """

        def __init__(self, lock_manager: PrivacyLockManager, parent: Optional[QWidget] = None, *, startup=False) -> None:
            super().__init__(parent)
            self.lock_manager = lock_manager
            from build_info import PRODUCT_NAME, VERSION
            self.setWindowTitle(f"{PRODUCT_NAME} V{VERSION} — 應用程式已鎖定")
            self.setModal(True)
            self.setWindowFlags(
                Qt.WindowType.Dialog
                | Qt.WindowType.WindowTitleHint
                | Qt.WindowType.CustomizeWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
            )
            self.resize(400, 210)
            self.setStyleSheet(
                """
                QDialog { background-color: #1E1F22; color: #E6E8EC; font-family: "Noto Sans TC", sans-serif; }
                QLineEdit { background-color: #141518; color: #FFFFFF; border: 1px solid #4A5568; padding: 8px; border-radius: 4px; }
                QPushButton { background-color: #2B6CB0; color: #FFFFFF; padding: 8px 14px; border-radius: 4px; }
                """
            )
            layout = QVBoxLayout(self)
            title = QLabel("目前已鎖定（照片與預覽視窗已隱藏）")
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(title)

            self.pwd_input = QLineEdit()
            self.pwd_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.pwd_input.setPlaceholderText("請輸入解除鎖定密碼")
            self.pwd_input.returnPressed.connect(self._try_unlock)
            layout.addWidget(self.pwd_input)

            self.err_label = QLabel("")
            self.err_label.setStyleSheet("color: #FC8181;")
            layout.addWidget(self.err_label)

            btn_unlock = QPushButton("解除鎖定")
            btn_unlock.clicked.connect(self._try_unlock)
            layout.addWidget(btn_unlock)
            if startup:
                quit_button=QPushButton("離開程式");quit_button.clicked.connect(lambda:self.done(QDialog.DialogCode.Rejected));layout.addWidget(quit_button)

        def _try_unlock(self) -> None:
            if self.lock_manager.unlock(self.pwd_input.text()):
                self.accept()
            else:
                self.err_label.setText("密碼錯誤，請重新輸入")
                self.pwd_input.clear()

        def keyPressEvent(self, event: Any) -> None:
            if event.key() == Qt.Key.Key_Escape:
                event.ignore()
                return
            super().keyPressEvent(event)

        def reject(self) -> None:
            if self.lock_manager.state.locked:
                return
            super().reject()

        def closeEvent(self, event: Any) -> None:
            if self.lock_manager.state.locked:
                event.ignore()
                return
            event.accept()


    class PrivacyController(QObject):
        """Single GUI controller for the existing lock manager; no file encryption."""
        def __init__(self, browser, manager):
            super().__init__(browser)
            self.browser, self.manager = browser, manager
            self.dialog = None
            QApplication.instance().installEventFilter(self)
            self.timer = QTimer(self);self.timer.setInterval(1000);self.timer.timeout.connect(self.idle);self.timer.start()

        def eventFilter(self, obj, event):
            if not self.manager.state.locked and event.type() in (QEvent.Type.KeyPress,QEvent.Type.MouseButtonPress,QEvent.Type.MouseMove,QEvent.Type.Wheel,QEvent.Type.TouchBegin):
                self.manager.record_activity()
            return False

        def idle(self):
            # Do not interrupt a modal transaction or screen capture; lock at the next safe point.
            if self.dialog or QApplication.activeModalWidget() or getattr(self.browser.integration,'capture_busy',False): return
            state=self.manager.state
            if state.enabled and not state.locked and time.monotonic()-state.last_activity_ts>=state.idle_timeout_sec:
                self.lock()

        def lock(self):
            if self.dialog or self.manager.state.locked: return
            if not self.manager.state.enabled:
                return self.browser.error('請先啟用應用程式密碼鎖。')
            if getattr(self.browser.integration,'capture_busy',False): return
            self.manager.register_protected_windows([w for w in QApplication.topLevelWidgets() if w.isVisible()])
            self.dialog=NonBypassableLockDialog(self.manager)
            try:
                self.manager.lock_now()
                self.dialog.exec()
            finally:
                self.dialog.deleteLater();self.dialog=None
            if self.manager.state.locked: QApplication.quit()

        def settings(self):
            m=self.manager
            def password(label):
                value,ok=QInputDialog.getText(self.browser,'應用程式密碼鎖',label,QLineEdit.EchoMode.Password)
                return value if ok else None
            try:
                if not m.state.enabled:
                    p=password('設定密碼（至少 4 字元；僅鎖定程式，不加密照片）')
                    if p is None:return
                    if password('再次輸入密碼')!=p: return self.browser.error('密碼不一致，未變更設定。')
                    minutes,ok=QInputDialog.getInt(self.browser,'閒置鎖定','閒置分鐘數',5,1,1440)
                    if ok:m.enable_lock(p,minutes*60)
                else:
                    choice,ok=QInputDialog.getItem(self.browser,'應用程式密碼鎖','設定',['變更密碼','停用密碼鎖'],0,False)
                    if not ok:return
                    old=password('輸入目前密碼')
                    if old is None:return
                    if choice=='停用密碼鎖':success=m.disable_lock(old)
                    else:
                        new=password('輸入新密碼（至少 4 字元）')
                        if new is None:return
                        if password('再次輸入新密碼')!=new:return self.browser.error('密碼不一致，未變更設定。')
                        success=m.change_password(old,new)
                    if not success:return self.browser.error('密碼錯誤，未變更設定。')
                m.record_activity()
            except (OSError,ValueError) as exc:self.browser.error(exc)
