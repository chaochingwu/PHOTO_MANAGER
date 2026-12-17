"""Explicit TAG editor for one or many selected photos."""
from collections import Counter

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QRadioButton,
    QButtonGroup, QDialogButtonBox,
)

from catalog_search import split_tags


class TagEditorDialog(QDialog):
    APPEND = "append"
    REPLACE = "replace"

    def __init__(self, parent, paths, tags_by_path):
        super().__init__(parent)
        self.paths = tuple(paths)
        self.tags_by_path = tags_by_path or {}
        self.setWindowTitle("編輯 TAG - PRISMORA")
        self.setObjectName("tagEditorDialog")
        self.resize(560, 330)

        ordered = [list(self.tags_by_path.get(str(p.resolve()), [])) for p in self.paths]
        tag_sets = [tuple(tags) for tags in ordered]
        self.same_existing = bool(tag_sets) and all(x == tag_sets[0] for x in tag_sets)
        self.common_tags = list(tag_sets[0]) if self.same_existing else []
        counts = Counter(tag for tags in ordered for tag in set(tags))

        root = QVBoxLayout(self)
        title = QLabel(f"已選取 {len(self.paths):,} 張照片")
        title.setObjectName("tagEditorSelectionSummary")
        root.addWidget(title)

        if len(self.paths) == 1:
            existing_text = "目前 TAG：" + (", ".join(ordered[0]) if ordered[0] else "（尚無 TAG）")
        else:
            summary = "、".join(f"{name}（{count}/{len(self.paths)}）" for name, count in sorted(counts.items()))
            existing_text = "所選照片現有 TAG：" + (summary if summary else "（尚無 TAG）")
            if not self.same_existing:
                existing_text += "\n各照片標籤不同；取代模式會將所有選取照片統一成下方清單。"
        self.existing_label = QLabel(existing_text)
        self.existing_label.setWordWrap(True)
        self.existing_label.setObjectName("tagEditorExistingTags")
        root.addWidget(self.existing_label)

        self.append_radio = QRadioButton("追加 TAG（保留每張照片原有標籤）")
        self.replace_radio = QRadioButton("取代全部 TAG（所選照片套用相同清單）")
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.append_radio)
        self.mode_group.addButton(self.replace_radio)
        root.addWidget(self.append_radio)
        root.addWidget(self.replace_radio)

        self.tags_edit = QLineEdit()
        self.tags_edit.setObjectName("tagEditorInput")
        self.tags_edit.setPlaceholderText("例如：帥哥,我兒子")
        root.addWidget(self.tags_edit)

        self.hint = QLabel("多個 TAG 請用半形逗號 , 分隔，例如：帥哥,我兒子。也支援中文逗號「，」及頓號「、」。")
        self.hint.setWordWrap(True)
        self.hint.setObjectName("tagEditorHint")
        root.addWidget(self.hint)

        self.warning = QLabel("注意：取代模式會移除所選照片原有、但未列在輸入清單中的 TAG。")
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet("color: #D69A35;")
        root.addWidget(self.warning)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("儲存 TAG")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._replace_seed = ", ".join(self.common_tags) if self.same_existing else ""
        self._last_mode = None
        if len(self.paths) == 1:
            self.replace_radio.setChecked(True)
        else:
            self.append_radio.setChecked(True)
        self.append_radio.toggled.connect(self._mode_changed)
        self.replace_radio.toggled.connect(self._mode_changed)
        self._mode_changed()

    def _mode_changed(self, *_):
        mode = self.REPLACE if self.replace_radio.isChecked() else self.APPEND
        replacing = mode == self.REPLACE
        self.warning.setVisible(replacing)
        if mode != self._last_mode:
            if replacing:
                self.tags_edit.setText(self._replace_seed if self.same_existing else "")
            else:
                # In append mode the input means only the new tags to add.
                self.tags_edit.clear()
            self._last_mode = mode

    def mode(self):
        return self.REPLACE if self.replace_radio.isChecked() else self.APPEND

    def tags(self):
        return split_tags(self.tags_edit.text())
