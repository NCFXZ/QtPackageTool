# SPDX-License-Identifier: GPL-3.0-or-later
"""Project tools opened from the advanced options, built from the same cards and leaving the main page unchanged."""

from pathlib import Path

from PyQt6.QtCore import QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import QApplication, QFileDialog
from qfluentwidgets import PushButton
from UI.ui_motion import ComboBox, EditableComboBox

from app.localization import tr, error_text
# Through the module, so tests can replace the profile store.
from app import profiles
from UI import ui_icons as icons
from UI import ui_layout_settings as ls
from UI.ui_dialog_rendering import CachedMessageBox as MessageBox, CachedShadowMessageBoxBase
from UI.ui_build_options import (
    DIALOG_WIDTH, HintListWidget, action_row, checkable_item, checked_texts, compact_buttons, dialog_heading,
    list_card, option_card, progress_ring, set_caption, set_status, status_label,
)

PROBE_MODULES = ("Core", "Widgets", "Quick")
SUGGESTION_LIST_HEIGHT = 160


def _confirm(parent, title: str, content: str, action: str) -> bool:
    box = MessageBox(tr(title), content, parent)
    box.yesButton.setText(tr(action))
    box.cancelButton.setText(tr("Cancel"))
    try:
        return bool(box.exec())
    finally:
        box.deleteLater()


class ProfilesDialog(CachedShadowMessageBoxBase):
    session_loaded = pyqtSignal(object)

    def __init__(self, session, parent=None, *, export_session=None):
        super().__init__(parent)
        self.store = profiles.ProfileStore()
        self.session = session
        self.export_data = export_session or session
        self._saved = []
        self.widget.setFixedWidth(DIALOG_WIDTH)
        self.viewLayout.addLayout(dialog_heading("Project Profiles", "Saved and exported profiles hide sensitive arguments"))
        self.names = EditableComboBox()
        self.names.setPlaceholderText(tr("Profile name"))
        self.names.setFixedSize(ls.FORM_FIELD_WIDTH, ls.CONTROL_HEIGHT)
        self.save_button = self._button(icons.SAVE_PROFILE, "Save Current", self._save)
        self.delete_button = self._button(icons.DELETE_PROFILE, "Delete Profile", self._delete)
        for title, caption, control in (
            ("Profile", "Choose a saved profile or type a name for the current settings", self.names),
            ("Saved Profiles", "Save the current settings under this name, or delete the saved profile",
             action_row(self.save_button, self.delete_button, width=ls.FORM_FIELD_WIDTH)),
            ("Project File", "Share the settings as JSON; paths are stored relative to the file",
             action_row(self._button(icons.IMPORT_PROFILE, "Import...", self._import),
                        self._button(icons.EXPORT_PROFILE, "Export Profile...", self._export), width=ls.FORM_FIELD_WIDTH)),
            ("Command Line", "Export a batch job file or copy the matching CLI command",
             action_row(self._button(icons.EXPORT_BATCH, "Export Batch...", self._batch),
                        self._button(icons.COPY_COMMAND, "Copy CLI Command", self._command), width=ls.FORM_FIELD_WIDTH)),
        ):
            self.viewLayout.addWidget(option_card(title, caption, control))
        self.status = status_label()
        self.viewLayout.addWidget(self.status)
        self.yesButton.setText(tr("Load Profile"))
        self.cancelButton.setText(tr("Close"))
        self.names.textChanged.connect(self._update_actions)
        self._refresh()

    def _button(self, icon, text: str, action) -> PushButton:
        button = PushButton(icon, tr(text))
        button.setFixedHeight(ls.CONTROL_HEIGHT)
        button.clicked.connect(lambda checked=False: self._perform(action))
        return button

    def _name(self) -> str:
        return self.names.text().strip()

    def _refresh(self, selected: str = "") -> None:
        self._saved = self.store.names()
        with QSignalBlocker(self.names):
            self.names.clear()
            self.names.addItems(self._saved)
            self.names.setText(selected)
        self._update_actions()

    def _update_actions(self) -> None:
        name = self._name()
        self.save_button.setEnabled(bool(name))
        self.delete_button.setEnabled(name in self._saved)
        self.yesButton.setEnabled(name in self._saved)

    def _perform(self, action) -> None:
        try:
            action()
        except (OSError, ValueError, RuntimeError) as exc:
            set_status(self.status, error_text(exc), error=True)

    def _replace_allowed(self, name: str) -> bool:
        return name not in self._saved or _confirm(
            self, "Replace Profile", tr('A profile named "{name}" already exists. Replace it?').format(name=name), "Replace")

    def _save(self) -> None:
        name = self._name()
        if not self._replace_allowed(name):
            return
        self.store.save(name, self.session)
        self._refresh(name)
        set_status(self.status, tr("Profile saved. Exported secrets must be entered again before building."))

    def _delete(self) -> None:
        name = self._name()
        if not _confirm(self, "Delete Profile", tr('Delete the profile "{name}"? This cannot be undone.').format(name=name),
                        "Delete"):
            return
        self.store.delete(name)
        self._refresh()
        set_status(self.status, tr("Profile deleted."))

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Import Profile"), "", tr("JSON Files (*.json)"))
        if not path:
            return
        name, session = profiles.load_profile(Path(path))
        if not self._replace_allowed(name):
            return
        self.store.save(name, session)
        self._refresh(name)
        set_status(self.status, tr("Profile imported. Review paths and redacted values before building."))

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Export Profile"), "project.json", tr("JSON Files (*.json)"))
        if path:
            profiles.export_session(self.export_data, Path(path), name=self._name() or "Project")
            set_status(self.status, tr("Profile exported."))

    def _batch(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Export Batch"), "jobs.json", tr("JSON Files (*.json)"))
        if path:
            profiles.export_batch(self.export_data, Path(path))
            set_status(self.status, tr("Batch configuration exported."))

    def _command(self) -> None:
        QApplication.clipboard().setText(profiles.cli_command(self.export_data))
        set_status(self.status, tr("CLI command copied. Review redacted values before use."))

    def validate(self) -> bool:
        try:
            self.session_loaded.emit(self.store.get(self._name()))
            return True
        except (OSError, ValueError, KeyError) as exc:
            set_status(self.status, error_text(exc), error=True)
            return False


class ToolchainDialog(CachedShadowMessageBoxBase):
    """The compilers that match the selected kit, their verified state, deep checks and rescanning."""

    probe_requested = pyqtSignal(object)
    refresh_requested = pyqtSignal()

    def __init__(self, compilers=(), selected=None, parent=None, *, modules=PROBE_MODULES):
        super().__init__(parent)
        self._checking = self._scanning = False
        self.widget.setFixedWidth(DIALOG_WIDTH)
        self.viewLayout.addLayout(dialog_heading("Toolchain", "Compilers that match the selected Qt kit"))

        self.choice = ComboBox()
        self.choice.setFixedSize(ls.FORM_FIELD_WIDTH, ls.CONTROL_HEIGHT)
        compiler = option_card("Compiler", "", self.choice)
        self.compatibility = compiler.caption_label
        self.viewLayout.addWidget(compiler)

        self.module = ComboBox()
        self.check_button = PushButton(icons.DEEP_CHECK, tr("Run Check"))
        compact_buttons(self.check_button)
        self.module.setFixedSize(ls.FORM_FIELD_WIDTH - ls.CONTROL_SPACING - self.check_button.width(), ls.CONTROL_HEIGHT)
        ls.watch_action_fonts(self._fit_check_controls, self.check_button)
        self.check_button.clicked.connect(lambda: self.probe_requested.emit(self.module.currentText()))
        self._check_ring = progress_ring()
        self.check_status = status_label()
        self.viewLayout.addWidget(list_card(
            "Deep Check", "Builds and starts a temporary project with the selected kit",
            action_row(self._check_ring, self.module, self.check_button), self.check_status))

        self.rescan_button = PushButton(icons.RESCAN_TOOLCHAINS, tr("Rescan Toolchains"))
        ls.fit_action_width(self.rescan_button)
        self.rescan_button.clicked.connect(self._rescan)
        self._scan_ring = progress_ring()
        self.viewLayout.addWidget(option_card(
            "Installed Toolchains", "Search this computer again for Qt kits and compilers",
            action_row(self._scan_ring, self.rescan_button)))

        self.yesButton.setText(tr("Use Compiler"))
        self.cancelButton.setText(tr("Close"))
        self.set_compilers(compilers, selected, modules)

    def set_compilers(self, compilers, selected=None, modules=PROBE_MODULES) -> None:
        """List the compilers again, keeping the current choice when it is still available."""
        current = self.choice.currentData() or selected
        with QSignalBlocker(self.choice):
            self.choice.clear()
            for compiler in compilers:
                self.choice.addItem(compiler.label, userData=compiler)
            matches = [index for index in range(self.choice.count()) if self.choice.itemData(index) == current]
            self.choice.setCurrentIndex(matches[0] if matches else 0 if self.choice.count() else -1)
        module = self.module.currentText()
        self.module.clear()
        self.module.addItems(list(modules))
        if module in modules:
            self.module.setCurrentText(module)
        self._update_actions()

    def selected_compiler(self):
        return self.choice.currentData()

    def _fit_check_controls(self):
        compact_buttons(self.check_button)
        self.module.setFixedWidth(ls.FORM_FIELD_WIDTH - ls.CONTROL_SPACING - self.check_button.width())

    def set_compatibility(self, text: str) -> None:
        set_caption(self.compatibility, text)

    def set_checking(self, checking: bool, text: str = "", *, error: bool = False) -> None:
        self._checking = checking
        self._check_ring.setVisible(checking)
        set_status(self.check_status, text, error=error)
        self._update_actions()

    def set_scanning(self, scanning: bool) -> None:
        self._scanning = scanning
        self._scan_ring.setVisible(scanning)
        self._update_actions()

    def _rescan(self) -> None:
        self.set_scanning(True)
        self.refresh_requested.emit()

    def _update_actions(self) -> None:
        idle = not (self._checking or self._scanning)
        available = idle and self.choice.count() > 0
        self.choice.setEnabled(available)
        self.yesButton.setEnabled(available)
        for widget in (self.module, self.check_button):
            widget.setEnabled(available and self.module.count() > 0)
        self.rescan_button.setEnabled(idle)


class SuggestedFoldersDialog(CachedShadowMessageBoxBase):
    """DLL folders named by the project's configuration; only the ones the user checks are added."""

    def __init__(self, folders, parent=None):
        super().__init__(parent)
        self.widget.setFixedWidth(DIALOG_WIDTH)
        self.viewLayout.addLayout(dialog_heading("Suggested DLL Folders",
                                                 "Add suggested folders only if they belong to this project"))
        self.folders = HintListWidget("")
        self.folders.setFixedHeight(SUGGESTION_LIST_HEIGHT)
        for folder in folders:
            self.folders.addItem(checkable_item(folder, False))
        self.folders.itemChanged.connect(self._update_actions)
        self.viewLayout.addWidget(list_card(
            "Found Folders", "Read from the project's CMake, vcpkg and Conan files", None, self.folders))
        self.yesButton.setText(tr("Add Folders"))
        self.cancelButton.setText(tr("Cancel"))
        self._update_actions()

    def selected_folders(self) -> list[str]:
        return checked_texts(self.folders)

    def _update_actions(self) -> None:
        self.yesButton.setEnabled(bool(self.selected_folders()))
