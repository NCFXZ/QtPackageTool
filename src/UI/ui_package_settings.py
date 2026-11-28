# Qt Package Tool - A PyQt6-based application
# Copyright (c) 2025 NCFXZ
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import sys
import os

from PyQt6.QtWidgets import (
    QVBoxLayout,
    QHBoxLayout,
    QApplication,
    QCompleter,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)
from PyQt6.QtCore import QEvent, QMimeData, QStringListModel, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from qfluentwidgets import (
    PushButton,
    LineEdit,
    SimpleCardWidget,
    FluentIconBase,
    TitleLabel,
    StrongBodyLabel,
    BodyLabel,
    CaptionLabel,
    isDarkTheme,
)

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import UI.ui_layout_settings as ls
from UI.ui_motion import ComboBox, EditableComboBox, SmoothScrollArea, TableWidget
from build.options import BuildOptions
from UI import ui_icons as icons
from UI.i18n import LocalizedPage, tr
from app.localization import error_text
from UI.ui_build_options import DEPLOY, options_summary


# (label, value, caption) for each choice; the caption explains the selected choice.
PACKAGE_FORMATS = (
    ("Folder", "folder", "Runs directly from the output folder"),
    ("ZIP Archive", "zip", "The package folder compressed into one file"),
    ("Installer", "inno", "Requires Inno Setup 6 or 7; the installer is created but not run"),
)
BUILD_FILE_CHOICES = (
    ("Keep", "keep", "Temporary build files are kept after every build"),
    ("Clean on Success", "success", "Removed after a successful build and kept after a failure"),
    ("Always Clean", "always", "Removed after every build, including failed ones"),
)
ADVANCED_SUMMARY_ITEMS = 3


def local_paths(mime: QMimeData) -> list[str]:
    urls = mime.urls() if mime.hasUrls() else []
    paths = [url.toLocalFile() for url in urls if url.isLocalFile()]
    return paths if paths and len(paths) == len(urls) else []


def project_file(mime: QMimeData, *, allow_executable: bool = False) -> str:
    """Return the dropped .pro or CMakeLists.txt file, if exactly one was dropped."""
    paths = local_paths(mime)
    if len(paths) != 1:
        return ""
    name = paths[0].replace("\\", "/").rsplit("/", 1)[-1].casefold()
    return paths[0] if name.endswith(".pro") or name == "cmakelists.txt" or (allow_executable and name.endswith(".exe")) else ""


def table_item(text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    item.setToolTip(text)
    return item


class PathTable(TableWidget):
    """
    Table that shows a hint while empty and can accept dropped local files and folders.
    """

    paths_dropped = pyqtSignal(list)

    def __init__(self, parent: QWidget, accept_drops: bool = False):
        super().__init__(parent)
        self._placeholder = ""
        self._column_weights: tuple[int, ...] = ()
        self.setAcceptDrops(accept_drops)
        self.viewport().setAcceptDrops(accept_drops)
        model = self.model()
        model.rowsInserted.connect(self.viewport().update)
        model.rowsRemoved.connect(self.viewport().update)
        for signal in (model.rowsInserted, model.rowsRemoved, model.dataChanged, model.headerDataChanged):
            signal.connect(self._fit_columns)

    def setPlaceholderText(self, text: str) -> None:
        self._placeholder = text
        self.viewport().update()

    def set_column_weights(self, weights: tuple[int, ...]) -> None:
        """Share the width by weight; a weight of 0 fits that column to its content."""
        self._column_weights = weights
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setStretchLastSection(False)
        self._fit_columns()

    def _fit_columns(self) -> None:
        if not self._column_weights:
            return
        header = self.horizontalHeader()
        available = self.viewport().width()
        fitted = {
            column: max(header.sectionSizeHint(column), self.sizeHintForColumn(column)) + ls.TABLE_CELL_PADDING
            for column, weight in enumerate(self._column_weights) if not weight
        }
        remaining = max(available - sum(fitted.values()), 0)
        total = sum(self._column_weights) or 1
        widths = [fitted.get(column, remaining * weight // total) for column, weight in enumerate(self._column_weights)]
        widths[-1] += max(available - sum(widths), 0)
        for column, width in enumerate(widths):
            self.setColumnWidth(column, width)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_columns()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.rowCount() or not self._placeholder:
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor(ls.SECONDARY_TEXT_DARK if isDarkTheme() else ls.SECONDARY_TEXT_LIGHT))
        painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder)

    def dragEnterEvent(self, event) -> None:
        if local_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        self.dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        paths = local_paths(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.paths_dropped.emit(paths)


class QtPackageSettingsUI(LocalizedPage):
    project_dropped = pyqtSignal(str)

    def __init__(self):
        """
        Initialize the QtPackageSettingsUI.
        """
        super().__init__()
        self.setObjectName("QtPackageSettingsUI")
        self._kit_scanning = False
        self._kit_placeholder = "Select a Qt kit"
        self._dependency_placeholder = "Select a Qt kit first"
        self._action_column = []
        self._project_kind = ""
        self._advanced = (BuildOptions(), "")
        self.setup_ui()
        self.setAcceptDrops(True)

    def setup_ui(self) -> None:
        """
        Setup the UI components.
        """
        layout = ls.page_content_layout(self)
        layout.addWidget(self.localized(TitleLabel(self), "Project Setup"))
        layout.addSpacing(ls.PAGE_MARGIN)

        layout.addWidget(self.localized(StrongBodyLabel(self), "Environment"))
        self.kit_combo = ComboBox(self)
        self.kit_combo.setFixedSize(ls.FORM_FIELD_WIDTH, ls.CONTROL_HEIGHT)
        self.env_button = self._action(icons.BROWSE, "Browse...")
        self.set_kit_search_state(False)
        layout.addWidget(ls.form_card(self._form_row(
            icons.QT_KIT, "Qt Kit", self.kit_combo, self.env_button,
            caption="MinGW or MSVC is matched automatically",
        )))

        layout.addSpacing(ls.SECTION_SPACING)
        layout.addWidget(self.localized(StrongBodyLabel(self), "Project"))

        # The project file decides the packaging mode: an .exe is deployed without building.
        self.project_select_edit = self._path_edit("Select a .pro, CMakeLists.txt or .exe file")
        self.project_button = self._action(icons.BROWSE, "Browse...")
        self.project_caption = self._caption()
        layout.addWidget(ls.form_card(self._form_row(
            icons.PROJECT, "Project Selection", self.project_select_edit, self.project_button,
            caption=self.project_caption,
        )))

        self.output_path_edit = self._path_edit("Select an output folder")
        self.output_path_button = self._action(icons.BROWSE, "Browse...")
        layout.addWidget(ls.form_card(self._form_row(
            icons.OUTPUT, "Output Path", self.output_path_edit, self.output_path_button,
            caption="One subfolder per package",
        )))

        self.format_combo = self._combo(PACKAGE_FORMATS)
        self.format_caption = self._caption()
        layout.addWidget(ls.form_card(self._form_row(
            icons.PACKAGE_FORMAT, "Package Format", self.format_combo, caption=self.format_caption,
        )))

        self.package_name_edit = LineEdit(self)
        self.package_name_edit.setFixedSize(ls.FORM_FIELD_WIDTH, ls.CONTROL_HEIGHT)
        self.package_name_edit.setClearButtonEnabled(True)
        self.bind_text(self.package_name_edit.setPlaceholderText, "Name")
        self.package_version_edit = LineEdit(self)
        self.package_version_edit.setText("1.0.0")
        self.bind_text(self.package_version_edit.setPlaceholderText, "Version")
        self.package_details_card = ls.form_card(self._form_row(
            icons.PACKAGE_DETAILS, "Name and Version", self.package_name_edit, self.package_version_edit,
            caption="The name defaults to the program name",
        ))
        layout.addWidget(self.package_details_card)

        layout.addSpacing(ls.SECTION_SPACING)
        layout.addWidget(self.localized(StrongBodyLabel(self), "Build"))

        self.build_combo_box = ComboBox(self)
        self.build_combo_box.addItem("Release", userData=True)
        self.build_combo_box.addItem("Debug", userData=False)
        self.build_combo_box.addItem("RelWithDebInfo", userData="RelWithDebInfo")
        self.build_combo_box.addItem("MinSizeRel", userData="MinSizeRel")
        layout.addWidget(ls.form_card(self._form_row(
            icons.BUILD_MODE, "Build Mode", self.build_combo_box
        )))

        self.build_files_combo = self._combo(BUILD_FILE_CHOICES)
        self.build_files_caption = self._caption()
        layout.addWidget(ls.form_card(self._form_row(
            icons.CLEAN_BUILD_FILES, "Build Files", self.build_files_combo, caption=self.build_files_caption,
        )))

        self.advanced_button = self._action(icons.EDIT_OPTIONS, "Edit...")
        self.advanced_caption = self._caption()
        layout.addWidget(ls.form_card(self._form_row(
            icons.ADVANCED_OPTIONS, "Advanced Options", self.advanced_button, caption=self.advanced_caption,
        )))

        layout.addSpacing(ls.SECTION_SPACING)
        layout.addWidget(self.localized(StrongBodyLabel(self), "External Files & Dependencies"))

        self.external_table = self._table((65, 35), accept_drops=True)
        self.external_table.itemChanged.connect(self._validate_external_paths)
        self.bind_text(self.external_table.setPlaceholderText, "Drop files or folders here, or use the buttons above")
        self.external_file_button = self._action(icons.ADD_EXTERNAL_FILE, "Select File")
        self.external_folder_button = self._action(icons.ADD_EXTERNAL_FOLDER, "Select Folder")
        self.external_remove_button = self._remove_action(self.external_table)
        layout.addWidget(self._table_card(
            self._form_row(
                icons.EXTERNAL_FILES, "Include External Files / Folders",
                self.external_file_button, self.external_folder_button,
            ),
            self.external_table, self.external_remove_button,
        ))

        self.dependencies_module_combo_box = EditableComboBox(self)
        self.dependencies_module_combo_box.setFixedSize(ls.FORM_FIELD_WIDTH, ls.CONTROL_HEIGHT)
        self.dependencies_module_combo_box.setMaxVisibleItems(12)
        self.dependencies_module_combo_box.setClearButtonEnabled(True)
        self.dependencies_module_combo_box.returnPressed.disconnect()
        self._dependency_names = QStringListModel(self)
        completer = QCompleter(self._dependency_names, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.dependencies_module_combo_box.setCompleter(completer)
        self.dependencies_import_button = self._action(icons.IMPORT_DEPENDENCY, "Import")
        self.dependencies_import_button.setDisabled(True)
        self.set_dependency_choices({})

        # A weight of 0 fits the type column to its content; the source path gets the most room.
        self.dependencies_table = self._table((24, 0, 46, 30))
        self.bind_text(self.dependencies_table.setPlaceholderText, "Search for a dependency above and import it")
        self.dependencies_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.dependencies_remove_button = self._remove_action(self.dependencies_table)
        layout.addWidget(self._table_card(
            self._form_row(
                icons.DEPENDENCIES, "Include Qt Dependencies",
                self.dependencies_module_combo_box, self.dependencies_import_button,
                caption="Libraries, plugins, QML modules",
            ),
            self.dependencies_table, self.dependencies_remove_button,
        ))

        layout.addStretch(1)
        self._set_table_headers()
        self.format_combo.currentIndexChanged.connect(self._format_changed)
        self.build_files_combo.currentIndexChanged.connect(self._refresh_captions)
        self.set_project_kind("")
        self.set_advanced_summary(BuildOptions(), "")
        self._format_changed()
        self._fit_action_column()

    def _action(self, icon: FluentIconBase, label: str) -> PushButton:
        button = self.localized(PushButton(icon, "", self), label)
        self._action_column.append(button)
        return button

    def _combo(self, choices: tuple[tuple[str, str, str], ...]) -> ComboBox:
        combo = ComboBox(self)
        for label, value, _ in choices:
            combo.addItem(tr(label), userData=value)
        self._action_column.append(combo)
        return combo

    def _caption(self) -> CaptionLabel:
        return ls.ElidedCaptionLabel(self)

    def _fit_action_column(self) -> None:
        """Keep every button and short choice on the right of the cards in one column of equal width."""
        ls.fit_action_width(*self._action_column, self.build_combo_box, followers=(self.package_version_edit,))

    # Project-dependent texts

    def set_project_kind(self, kind: str) -> None:
        self._project_kind = kind
        current = self.build_combo_box.currentText()
        allowed = ("Release", "Debug") if kind == DEPLOY else ("Release", "Debug", "RelWithDebInfo", "MinSizeRel")
        if tuple(self.build_combo_box.itemText(i) for i in range(self.build_combo_box.count())) != allowed:
            from PyQt6.QtCore import QSignalBlocker
            with QSignalBlocker(self.build_combo_box):
                self.build_combo_box.clear()
                for mode in allowed:
                    self.build_combo_box.addItem(mode, userData=mode == "Release")
                self.build_combo_box.setCurrentText(current if current in allowed else "Release")
        self._refresh_captions()

    def project_kind(self) -> str:
        return self._project_kind

    def set_advanced_summary(self, options: BuildOptions, kind: str) -> None:
        self._advanced = (options, kind)
        # Preserve a restored configuration's identity even though new EXE
        # deployment choices only need Release and Debug runtime matching.
        if kind == DEPLOY and options.configuration and self.build_combo_box.findText(options.configuration) < 0:
            self.build_combo_box.addItem(options.configuration, userData=options.configuration != "Debug")
        self._refresh_captions()

    def package_format(self) -> str:
        return self.format_combo.currentData()

    def set_package_format(self, value: str) -> None:
        self.format_combo.setCurrentIndex(max(0, self.format_combo.findData(value)))

    def build_files(self) -> tuple[bool, bool]:
        """Whether to clean after a successful build and whether to keep the files of a failed one."""
        choice = self.build_files_combo.currentData()
        return choice != "keep", choice != "always"

    def set_build_files(self, clean: bool, keep_failed: bool) -> None:
        choice = "always" if clean and not keep_failed else "success" if clean else "keep"
        self.build_files_combo.setCurrentIndex(self.build_files_combo.findData(choice))

    def _format_changed(self) -> None:
        self.package_details_card.setVisible(self.package_format() != "folder")
        self._refresh_captions()

    def _refresh_captions(self) -> None:
        self.project_caption.setText(tr(
            "The program is deployed without building" if self._project_kind == DEPLOY
            else "Only build trusted qmake or CMake projects"
        ))
        for combo, caption, choices in (
            (self.format_combo, self.format_caption, PACKAGE_FORMATS),
            (self.build_files_combo, self.build_files_caption, BUILD_FILE_CHOICES),
        ):
            caption.setText(tr(next(text for _, value, text in choices if value == combo.currentData())))
        options, kind = self._advanced
        # Installer settings count only while the installer format is chosen.
        output_format = self.package_format()
        self.advanced_caption.setText(options_summary(options, kind, limit=ADVANCED_SUMMARY_ITEMS, output_format=output_format))
        self.advanced_caption.setToolTip(options_summary(options, kind, output_format=output_format))

    def _path_edit(self, placeholder: str) -> LineEdit:
        edit = LineEdit(self)
        edit.setReadOnly(True)
        edit.setAcceptDrops(False)
        edit.setFixedSize(ls.FORM_FIELD_WIDTH, ls.CONTROL_HEIGHT)
        self.bind_text(edit.setPlaceholderText, placeholder)
        edit.textChanged.connect(edit.setToolTip)
        return edit

    def _form_row(
        self, icon: FluentIconBase, title: str, *controls: QWidget, caption: str | CaptionLabel | None = None
    ) -> QHBoxLayout:
        """A card row; a caption given as a label is updated by the page instead of translated once."""
        heading = self.localized(BodyLabel(self), title)
        if isinstance(caption, str):
            caption = self.localized(CaptionLabel(self), caption)
        return ls.form_row(icon, heading, *controls, caption=caption)

    def _remove_action(self, table: QTableWidget) -> PushButton:
        """A remove button that is only enabled while the table has selected rows."""
        button = self._action(icons.REMOVE, "Remove")
        button.clicked.connect(lambda: self.remove_selected_rows(table))

        def sync() -> None:
            button.setEnabled(bool(table.selectedIndexes()))

        table.itemSelectionChanged.connect(sync)
        sync()
        return button

    def _table(self, column_weights: tuple[int, ...], accept_drops: bool = False) -> PathTable:
        table = PathTable(self, accept_drops)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        table.setBorderVisible(True)
        table.setBorderRadius(8)
        table.setFixedHeight(ls.TABLE_HEIGHT)
        table.setColumnCount(len(column_weights))
        table.set_column_weights(column_weights)
        table.verticalHeader().hide()
        return table

    def _table_card(self, header: QHBoxLayout, table: TableWidget, *buttons: PushButton) -> SimpleCardWidget:
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        ls.set_card_padding(layout)

        banner = QWidget(card)
        banner.setFixedHeight(ls.TABLE_HEADER_HEIGHT)
        banner.setLayout(header)
        layout.addWidget(banner)
        layout.addWidget(table)
        layout.addLayout(ls.centered_actions(*buttons))
        return card

    def add_external_row(self, source: str, destination: str) -> bool:
        """Add an external file or folder unless it is already listed."""
        normalized = os.path.normcase(os.path.normpath(source))
        if any(os.path.normcase(os.path.normpath(row[0])) == normalized for row in self.external_rows()):
            return False
        table = self.external_table
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, table_item(source))
        table.setItem(row, 1, table_item(destination))
        return True

    def external_rows(self) -> list[tuple[str, str]]:
        table = self.external_table
        return [
            (source.text(), destination.text())
            for row in range(table.rowCount())
            if (source := table.item(row, 0)) and (destination := table.item(row, 1))
        ]

    def _validate_external_paths(self, changed=None) -> None:
        from pathlib import Path
        from build.paths import deployment_path, resource_source
        from PyQt6.QtCore import QSignalBlocker
        from PyQt6.QtGui import QBrush
        root = Path(self.output_path_edit.text() or Path.cwd()).resolve()
        seen = set()
        with QSignalBlocker(self.external_table):
            for row in range(self.external_table.rowCount()):
                source, destination = self.external_table.item(row, 0), self.external_table.item(row, 1)
                if source is None or destination is None:
                    continue
                error = ""
                try:
                    selected = resource_source({"Source": source.text(), "Destination": destination.text()})
                    target = deployment_path(root, destination.text())
                    key = os.path.normcase(str(target))
                    if key in seen and selected.is_file():
                        raise ValueError(tr("Another resource uses this destination."))
                    seen.add(key)
                except (OSError, ValueError) as exc:
                    error = error_text(exc)
                destination.setForeground(QBrush(QColor("#ff99a4" if isDarkTheme() else "#c42b1c")) if error else QBrush())
                destination.setToolTip(error or destination.text())

    def add_dependency_row(self, dependency, debug: bool) -> bool:
        """Add a Qt dependency unless it is already listed."""
        if any(item.name == dependency.name for item in self.dependencies()):
            return False
        table = self.dependencies_table
        row = table.rowCount()
        table.insertRow(row)
        artifact = dependency.build_entries(debug)[0]
        for column, value in enumerate(
            (dependency.name, tr(dependency.kind), artifact["Source"], artifact["Destination"])
        ):
            table.setItem(row, column, table_item(value))
        table.item(row, 0).setData(Qt.ItemDataRole.UserRole, dependency)
        table.item(row, 1).setData(Qt.ItemDataRole.UserRole, dependency.kind)
        return True

    def dependencies(self) -> list:
        table = self.dependencies_table
        return [
            dependency for row in range(table.rowCount())
            if (item := table.item(row, 0)) and (dependency := item.data(Qt.ItemDataRole.UserRole))
        ]

    def update_dependency_paths(self, debug: bool) -> None:
        table = self.dependencies_table
        for row, dependency in enumerate(self.dependencies()):
            artifact = dependency.build_entries(debug)[0]
            for column, field in ((2, "Source"), (3, "Destination")):
                item = table.item(row, column)
                item.setText(artifact[field])
                item.setToolTip(artifact[field])

    @staticmethod
    def remove_selected_rows(table: QTableWidget) -> None:
        for row in sorted({index.row() for index in table.selectedIndexes()}, reverse=True):
            table.removeRow(row)

    def reveal(self, widget: QWidget) -> None:
        self.findChild(SmoothScrollArea).ensureWidgetVisible(widget, 0, ls.FORM_CARD_HEIGHT)
        widget.setFocus(Qt.FocusReason.OtherFocusReason)

    def dragEnterEvent(self, event) -> None:
        if project_file(event.mimeData(), allow_executable=True):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        self.dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        path = project_file(event.mimeData(), allow_executable=True)
        if path:
            event.acceptProposedAction()
            self.project_dropped.emit(path)

    def _set_table_headers(self) -> None:
        self.external_table.setHorizontalHeaderLabels(
            [tr("Source Path (Local File / Folder)"), tr("Destination Path (In Package)")]
        )
        self.dependencies_table.setHorizontalHeaderLabels(
            [tr("Dependency"), tr("Type"), tr("Source Path"), tr("Package Path")]
        )

    def set_kit_search_state(self, scanning: bool, placeholder: str = "Select a Qt kit") -> None:
        self._kit_scanning = scanning
        self._kit_placeholder = placeholder
        self.env_button.setDisabled(scanning)
        self.env_button.setText(tr("Scanning..." if scanning else "Browse..."))
        if self.kit_combo.currentIndex() < 0:
            self.kit_combo.setPlaceholderText(tr(placeholder))

    def set_dependency_choices(self, choices: dict, *, kit_selected: bool = False) -> None:
        combo = self.dependencies_module_combo_box
        combo.clear()
        for label, dependency in choices.items():
            combo.addItem(label, userData=dependency)
        combo.setCurrentIndex(-1)
        self._dependency_names.setStringList(list(choices))
        combo.setEnabled(bool(choices))
        if choices:
            self._dependency_placeholder = "Search installed dependencies"
        elif kit_selected:
            self._dependency_placeholder = "No Qt dependencies available"
        else:
            self._dependency_placeholder = "Select a Qt kit first"
        self._update_dependency_placeholder()

    def _update_dependency_placeholder(self) -> None:
        self.dependencies_module_combo_box.setPlaceholderText(tr(self._dependency_placeholder))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            for combo, choices in ((self.format_combo, PACKAGE_FORMATS), (self.build_files_combo, BUILD_FILE_CHOICES)):
                for index, (label, _, _) in enumerate(choices):
                    combo.setItemText(index, tr(label))
            self._refresh_captions()
            self._fit_action_column()
            self._set_table_headers()
            self.set_kit_search_state(self._kit_scanning, self._kit_placeholder)
            self._update_dependency_placeholder()
            for row in range(self.dependencies_table.rowCount()):
                kind = self.dependencies_table.item(row, 1)
                if kind is not None:
                    text = tr(kind.data(Qt.ItemDataRole.UserRole))
                    kind.setText(text)
                    kind.setToolTip(text)


if __name__ == "__main__":
    sys.argv += ["-platform", "windows:darkmode=0"]
    app = QApplication(sys.argv)
    window = QtPackageSettingsUI()
    window.show()
    sys.exit(app.exec())
