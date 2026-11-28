# SPDX-License-Identifier: GPL-3.0-or-later

"""Advanced project settings, kept outside the everyday packaging form."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QFileDialog, QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action, BodyLabel, CaptionLabel, DoubleSpinBox, IndeterminateProgressRing,
    LineEdit, PushButton, SimpleCardWidget,
    StrongBodyLabel, SubtitleLabel, SwitchButton, ToolButton, ToolTipFilter, isDarkTheme,
)

from app.localization import tr, error_text
from build.options import BuildOptions
from build.arguments import split_arguments, join_arguments
from UI import ui_icons as icons
from UI import ui_layout_settings as ls
from UI.ui_animated_section import AnimatedSection
from UI.ui_dialog_rendering import CachedShadowMessageBoxBase
from UI.ui_motion import DropDownPushButton, EditableComboBox, ListWidget, RoundMenu, ScrollArea, SplitPushButton
from UI.ui_control_motion import ResponsiveSwitchButton, VisibleProgressRing


# Project kinds decide which build settings apply; an empty kind shows them all.
CMAKE, QMAKE, DEPLOY = "cmake", "qmake", "deploy"

DIALOG_WIDTH = 700
# The settings area fits its content but always leaves a margin around the dialog.
CONTENT_MIN_HEIGHT = 200
DIALOG_MARGIN = 40
LIST_HEIGHT = 96
CARD_VERTICAL_INSET = 10
SCROLL_BAR_SPACE = 14
SUB_SETTING_INDENT = 24
RING_SIZE = 18
ERROR_TEXT_LIGHT = "#c42b1c"
ERROR_TEXT_DARK = "#ff99a4"
INSTALLER_FIELDS = ("installer_app_id", "publisher", "installer_icon", "license_file", "installer_languages",
                    "desktop_shortcut")


def distribution_summary(options: BuildOptions, output_format: str | None = None) -> list[str]:
    """Names of the distribution settings that differ from the defaults; installer ones only for installers."""
    defaults = BuildOptions()
    changed = lambda *names: any(getattr(options, name) != getattr(defaults, name) for name in names)
    parts = []
    if changed("no_translations", "translation_languages"):
        parts.append(tr("Qt translations"))
    if changed("no_opengl_sw", "no_system_d3d_compiler"):
        parts.append(tr("Graphics components"))
    if options.exclude_patterns:
        parts.append(tr("Exclusions: {count}").format(count=len(options.exclude_patterns)))
    if options.archive_symbols:
        parts.append(tr("Symbol archive"))
    if options.runtime_policy == "redist":
        parts.append(tr("Bundled runtime installer"))
    elif options.runtime_policy == "app-local":
        parts.append(tr("App-local runtime"))
    if (output_format or options.output_format) == "inno" and changed(*INSTALLER_FIELDS):
        parts.append(tr("Installer settings"))
    if options.sign_certificate or options.sign_thumbprint:
        parts.append(tr("Code signing"))
    if changed("stage_timeout", "total_timeout", "installer_timeout"):
        parts.append(tr("Time limits"))
    return parts


def options_summary(options: BuildOptions, kind: str = "", *, limit: int | None = None,
                    output_format: str | None = None) -> str:
    """One line naming the advanced settings that differ from the defaults for this kind of project."""
    parts = []
    if kind != DEPLOY:
        if kind != QMAKE:
            if options.preset:
                parts.append(tr("Preset: {name}").format(name=options.preset))
            if options.toolchain_file:
                parts.append(tr("Toolchain file"))
            if options.install:
                parts.append(tr("Install rules"))
        arguments = (() if kind == QMAKE else options.cmake_arguments) + (() if kind == CMAKE else options.qmake_arguments)
        if arguments:
            parts.append(tr("Extra arguments: {count}").format(count=len(arguments)))
        if options.targets:
            parts.append(tr("Targets: {count}").format(count=len(options.targets)))
    if options.dependency_paths:
        parts.append(tr("DLL folders: {count}").format(count=len(options.dependency_paths)))
    if options.qml_source:
        parts.append(tr("QML source folder"))
    if options.smoke_test:
        parts.append(tr("Smoke test"))
    parts += distribution_summary(options, output_format)
    if limit is not None and len(parts) > limit:
        parts[limit:] = [tr("{count} more").format(count=len(parts) - limit)]
    return " · ".join(parts) or tr("Using default settings")


# Cards and labels shared by the advanced dialogs and the project tools.

def card_texts(title: str, caption: str) -> tuple[QWidget, CaptionLabel]:
    """The translated title and caption of a card; the caption can be changed later."""
    # Wrapping keeps long translations inside the dialog instead of widening the cards.
    holder = QWidget()
    texts = QVBoxLayout(holder)
    texts.setContentsMargins(0, 0, 0, 0)
    texts.setSpacing(0)
    heading = BodyLabel(tr(title))
    text = CaptionLabel(tr(caption) if caption else "")
    text.setTextColor(ls.SECONDARY_TEXT_LIGHT, ls.SECONDARY_TEXT_DARK)
    for label in (heading, text):
        label.setWordWrap(True)
        texts.addWidget(label)
    set_caption(text, text.text())
    return holder, text


def set_caption(label: CaptionLabel, text: str) -> None:
    """An empty caption is hidden so the title stays centred in its card."""
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setVisible(bool(text))


def option_card(title: str, caption: str, *controls: QWidget) -> SimpleCardWidget:
    """A settings card like the project page: title and caption on the left, controls on the right."""
    card = SimpleCardWidget()
    card.setMinimumHeight(ls.FORM_CARD_HEIGHT)
    row = QHBoxLayout(card)
    row.setContentsMargins(ls.CARD_INSET, CARD_VERTICAL_INSET, ls.CARD_INSET, CARD_VERTICAL_INSET)
    row.setSpacing(ls.CONTROL_SPACING)
    texts, card.caption_label = card_texts(title, caption)
    row.addWidget(texts, 1, Qt.AlignmentFlag.AlignVCenter)
    for control in controls:
        row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
    return card


def list_card(title: str, caption: str, actions: QWidget | None, *items: QWidget) -> SimpleCardWidget:
    """A card whose content sits under the title, with the actions that change it on the right."""
    card = SimpleCardWidget()
    column = QVBoxLayout(card)
    ls.set_card_padding(column)
    header = QHBoxLayout()
    header.setSpacing(ls.CONTROL_SPACING)
    texts, card.caption_label = card_texts(title, caption)
    header.addWidget(texts, 1, Qt.AlignmentFlag.AlignVCenter)
    if actions is not None:
        header.addWidget(actions, 0, Qt.AlignmentFlag.AlignVCenter)
    column.addLayout(header)
    for item in items:
        column.addWidget(item)
    return card


def action_row(*widgets: QWidget, width: int = 0) -> QWidget:
    """Controls side by side; with a width, buttons share it so the right column lines up."""
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(ls.CONTROL_SPACING)
    for widget in widgets:
        row.addWidget(widget)
    if width:
        holder.setMinimumWidth(width)
    return holder


def compact_buttons(*buttons: PushButton) -> None:
    """Several buttons in one card: one shared width, as narrow as their texts allow."""
    ls.fit_action_width(*buttons, minimum_width=0)


def progress_ring() -> IndeterminateProgressRing:
    ring = VisibleProgressRing()
    ring.setFixedSize(RING_SIZE, RING_SIZE)
    ring.setStrokeWidth(2)
    ring.hide()
    return ring


def set_status(label: CaptionLabel, text: str, *, error: bool = False) -> None:
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setTextColor(*((ERROR_TEXT_LIGHT, ERROR_TEXT_DARK) if error else (ls.SECONDARY_TEXT_LIGHT, ls.SECONDARY_TEXT_DARK)))
    label.setVisible(bool(text))


def status_label() -> CaptionLabel:
    label = CaptionLabel()
    label.setWordWrap(True)
    set_status(label, "")
    return label


def dialog_heading(title: str, note: str, *extras: QWidget, right_margin: int = 0) -> QVBoxLayout:
    """The dialog title with optional buttons beside it and a short note below."""
    heading = QVBoxLayout()
    heading.setSpacing(2)
    # The right margin lines the buttons up with cards that leave room for a scroll bar.
    heading.setContentsMargins(0, 0, right_margin, 0)
    title_row = QHBoxLayout()
    title_row.addWidget(SubtitleLabel(tr(title)), 1)
    for extra in extras:
        title_row.addWidget(extra)
    heading.addLayout(title_row)
    if note:
        caption = CaptionLabel(tr(note))
        caption.setWordWrap(True)
        caption.setTextColor(ls.SECONDARY_TEXT_LIGHT, ls.SECONDARY_TEXT_DARK)
        heading.addWidget(caption)
    return heading


class SecondsSpinBox(DoubleSpinBox):
    """Seconds without trailing zeros, so whole values read as 10 rather than 10.000."""

    def __init__(self, minimum: float, maximum: float, value: float, *, decimals: int = 2, parent=None):
        super().__init__(parent)
        self.setDecimals(decimals)
        self.setRange(minimum, maximum)
        self.setValue(value)
        self.setFixedWidth(ls.ACTION_WIDTH)

    def textFromValue(self, value: float) -> str:
        locale = self.locale()
        text = locale.toString(float(value), "f", self.decimals())
        if not self.isGroupSeparatorShown():
            text = text.replace(locale.groupSeparator(), "")
        point = locale.decimalPoint()
        return text.rstrip("0").rstrip(point) if point in text else text


class HintListWidget(ListWidget):
    """A list that explains what to do while it is empty."""

    def __init__(self, hint: str, parent=None):
        super().__init__(parent)
        self._hint = hint
        self.setFixedHeight(LIST_HEIGHT)

    def hint(self) -> str:
        return self._hint

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.count() or not self._hint:
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor(ls.SECONDARY_TEXT_DARK if isDarkTheme() else ls.SECONDARY_TEXT_LIGHT))
        painter.drawText(self.viewport().rect().adjusted(12, 0, -12, 0),
                         Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._hint)


def checkable_item(text: str, checked: bool) -> QListWidgetItem:
    item = QListWidgetItem(text)
    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
    item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
    return item


def checked_texts(widget: ListWidget) -> list[str]:
    items = (widget.item(row) for row in range(widget.count()))
    return [item.text() for item in items if item.checkState() == Qt.CheckState.Checked]


class BuildOptionsDialog(CachedShadowMessageBoxBase):
    """
    Fluent dialog over the main window. Settings use the same cards as the project page, only those that
    apply to the project kind are shown, and lists replace typed paths and target names.
    """

    targets_requested = pyqtSignal(object)
    profiles_requested = pyqtSignal(object)
    toolchain_requested = pyqtSignal()
    suggestions_requested = pyqtSignal()
    TITLE = "Advanced Options"
    NOTE = "Optional settings are saved with this project"
    ACCEPT_TEXT = "Save Options"
    # Only the top-level dialog links to the project tools; nested dialogs edit settings only.
    PROJECT_TOOLS = True

    def __init__(self, options: BuildOptions, targets=(), parent=None, *, kind: str = "", presets=()):
        super().__init__(parent)
        self.setWindowTitle(tr(self.TITLE))
        self._original = options
        self.result_options = options
        self._kind = kind
        # Each setting's widget and how its value is read back.
        self._fields = {}
        self._readers = {}
        self._nested_groups = []
        self.available_targets = None
        self.widget.setFixedWidth(DIALOG_WIDTH)
        extras = (self._project_tools_button(),) if self.PROJECT_TOOLS else ()
        self.viewLayout.addLayout(dialog_heading(self.TITLE, self.NOTE, *extras, right_margin=SCROLL_BAR_SPACE))

        self.scroll = ScrollArea(self.widget)
        self.scroll.setWidgetResizable(True)
        self.scroll.enableTransparentBackground()
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QWidget()
        self._column = QVBoxLayout(self.content)
        # Leave room on the right for the scroll bar.
        self._column.setContentsMargins(0, 0, SCROLL_BAR_SPACE, 0)
        self._column.setSpacing(ls.PAGE_SPACING)
        self._sections(options, targets, presets)
        # Spare height stays below the cards instead of opening gaps between them.
        self._column.addStretch(1)
        self.scroll.setWidget(self.content)
        # Use exactly the dialog surface color while isolating lower dialogs' paints.
        self.content.setAutoFillBackground(False)
        self.setScrollBackgrounds(self.content, self.scroll.viewport())
        self.viewLayout.addWidget(self.scroll)

        self.error_label = CaptionLabel("", self.widget)
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        self.error_label.setTextColor(ERROR_TEXT_LIGHT, ERROR_TEXT_DARK)
        self.error_label.hide()
        self.viewLayout.addWidget(self.error_label)

        self.yesButton.setText(tr(self.ACCEPT_TEXT))
        self.cancelButton.setText(tr("Cancel"))
        self.scroll.setFixedHeight(CONTENT_MIN_HEIGHT)

    def _project_tools_button(self) -> DropDownPushButton:
        button = DropDownPushButton(tr("More Options"))
        menu = RoundMenu(parent=button)
        for icon, label, callback, enabled in (
            (icons.PROJECT_PROFILES, "Project Profiles...", self._request_profiles, True),
            # Deploying an existing program compiles nothing, so there is no compiler to choose.
            (icons.TOOLCHAIN, "Toolchain...", self.toolchain_requested.emit, self._kind != DEPLOY),
        ):
            action = Action(icon, tr(label), menu)
            action.setEnabled(enabled)
            action.triggered.connect(lambda checked=False, fn=callback: fn())
            menu.addAction(action)
        button.setMenu(menu)
        return button

    def _fit_height(self) -> None:
        """Show every card when the window allows it and scroll only when it does not."""
        # A resize/theme change can leave the parent's sizeHint cached at the
        # previous scroll height. Measure the unchanged layout items directly
        # instead of subtracting the current height from that stale total.
        def chrome_height(layout, width):
            margins = layout.contentsMargins()
            inner_width = width - margins.left() - margins.right()
            items = [layout.itemAt(index) for index in range(layout.count())
                     if not layout.itemAt(index).isEmpty()]
            height = margins.top() + margins.bottom() + max(0, len(items) - 1) * layout.spacing()
            for item in items:
                if item.widget() is self.scroll:
                    continue
                height += (chrome_height(self.viewLayout, inner_width) if item.layout() is self.viewLayout
                           else item.heightForWidth(inner_width) if item.hasHeightForWidth()
                           else item.sizeHint().height())
            return height

        frame = self.widget.contentsMargins()
        chrome = frame.top() + frame.bottom() + chrome_height(
            self.vBoxLayout, self.vBoxLayout.sizeHint().width())
        available = self.height() - 2 * DIALOG_MARGIN - chrome
        # Wrapped captions are measured at the dialog's fixed content width; their plain size hint assumes a
        # narrower one, and the scroll area may not have been laid out yet.
        margins = self.viewLayout.contentsMargins()
        width = DIALOG_WIDTH - margins.left() - margins.right() - 2 * self.scroll.frameWidth()
        needed = (self._column.totalHeightForWidth(width) if self._column.hasHeightForWidth()
                  else self._column.sizeHint().height())
        # Reserve the larger end once; revealing cards must not resize and
        # rebuild the dialog's shadow on every animation frame.
        needed += sum(group.parentWidget().reservedHeight - group.parentWidget().revealHeight
                      for group in self._nested_groups if group.parentWidget().animating)
        self.scroll.setFixedHeight(max(CONTENT_MIN_HEIGHT, min(needed, available)))

    def resizeEvent(self, event) -> None:
        # Showing the dialog delivers its first resize once the widgets are styled, so the hint is reliable here.
        super().resizeEvent(event)
        if hasattr(self, "scroll"):
            self._fit_height()

    # Sections

    def _sections(self, options: BuildOptions, targets, presets) -> None:
        if self._kind != DEPLOY:
            self._build_section(options, targets, presets)
        self._deployment_section(options)

    def _section(self, title: str) -> None:
        if self._column.count():
            self._column.addSpacing(ls.SECTION_SPACING)
        self._column.addWidget(StrongBodyLabel(tr(title)))

    def _build_section(self, options: BuildOptions, targets, presets) -> None:
        self._section("Build")
        if self._kind != QMAKE:
            preset = EditableComboBox()
            preset.addItems(list(presets))
            preset.setText(options.preset)
            preset.setPlaceholderText(tr("Not used"))
            preset.setFixedSize(ls.FORM_FIELD_WIDTH, ls.CONTROL_HEIGHT)
            self._register("preset", preset, lambda: preset.text().strip())
            self._card("CMake Preset", "Configure preset from CMakePresets.json", preset)
            self._card("CMake Toolchain File", "Optional .cmake file",
                       self._path_picker("toolchain_file", options.toolchain_file, "Not used",
                                         "CMake Files (*.cmake);;All Files (*)"))
            self._card("Extra CMake Arguments", "Space-separated; quote values with spaces",
                       self._arguments("cmake_arguments", options.cmake_arguments, "-DUSE_SQL=ON"))
            self._card("Use Project Install Rules", "Package the files from the project's install() rules",
                       self._switch("install", options.install))
        if self._kind != CMAKE:
            self._card("Extra qmake Arguments", "Space-separated; quote values with spaces",
                       self._arguments("qmake_arguments", options.qmake_arguments, "CONFIG+=console"))
        self._targets_card(options.targets)
        if targets:
            self.set_available_targets(targets)

    def _deployment_section(self, options: BuildOptions) -> None:
        self._section("Deployment")
        self._dll_folders_card(options.dependency_paths)
        self._card("QML Source Folder", "Extra folder scanned for QML imports",
                   self._path_picker("qml_source", options.qml_source, "Not used", "folder"))
        smoke = self._switch("smoke_test", options.smoke_test)
        self._card("Smoke Test", "Starts the package briefly on this computer; not a clean-machine test", smoke)
        seconds = SecondsSpinBox(0.1, 3600, options.smoke_timeout)
        self._register("smoke_timeout", seconds, seconds.value)
        self.smoke_settings = self._nested(
            self._card("Startup Arguments", "Space-separated; quote values with spaces",
                       self._arguments("smoke_arguments", options.smoke_arguments, "--self-test"), add=False),
            self._card("Working Folder", "Folder the program starts in",
                       self._path_picker("smoke_working_directory", options.smoke_working_directory,
                                         "Program folder", "folder"), add=False),
            self._card("Duration (seconds)", "How long the program is watched", seconds, add=False),
        )
        self._show_when(smoke, self.smoke_settings)
        self._distribution_card(options)

    def _nested(self, *cards: QWidget) -> AnimatedSection:
        """Settings that only matter for the card above, indented under it."""
        # Keep the gap inside the reveal. Hiding a separate column item would
        # otherwise remove its spacing abruptly at the end of the animation.
        trigger = self._column.takeAt(self._column.count() - 1).widget()
        slot = QWidget()
        nested = QVBoxLayout(slot)
        nested.setContentsMargins(0, 0, 0, 0)
        nested.setSpacing(0)
        nested.addWidget(trigger)
        holder = AnimatedSection(*cards, indent=SUB_SETTING_INDENT, spacing=ls.PAGE_SPACING,
                                 top_margin=ls.PAGE_SPACING)
        holder.transitionStarted.connect(self._fit_height)
        holder.transitionFinished.connect(self._fit_height)
        nested.addWidget(holder)
        self._column.addWidget(slot)

        def update_layout() -> None:
            if self.content.isVisible():
                # Complete both nested layout levels in the reveal's tick.
                # Queuing them separately lets the next paint use an old slot
                # height, stretching its trigger or delaying following cards.
                slot.updateGeometry()
                self._column.invalidate()
                self._column.activate()
                nested.activate()

        holder.heightChanged.connect(update_layout)
        self._nested_groups.append(holder.content)
        return holder

    def _show_when(self, switch: SwitchButton, settings: AnimatedSection, checked: bool = True) -> None:
        def update(value: bool) -> None:
            settings.setExpanded(value == checked)
        settings.setExpanded(switch.isChecked() == checked, animate=False)
        switch.checkedChanged.connect(update)

    def _distribution_card(self, options: BuildOptions) -> None:
        edit = PushButton(icons.EDIT_OPTIONS, tr("Edit..."))
        ls.fit_action_width(edit)
        edit.clicked.connect(self._edit_distribution)
        self.distribution_caption = self._card("Distribution Options", "", edit).caption_label
        self._show_distribution(options)

    def _show_distribution(self, options: BuildOptions) -> None:
        set_caption(self.distribution_caption, " · ".join(distribution_summary(options)) or tr("Using default settings"))

    def _request_profiles(self) -> None:
        try:
            self.profiles_requested.emit(self._collect())
        except ValueError as exc:
            self._show_error(str(exc))

    def _edit_distribution(self) -> None:
        from UI.ui_distribution_options import DistributionOptionsDialog
        # The settings on this dialog are read again when it is saved, so the nested one only needs the originals.
        dialog = DistributionOptionsDialog(self._original, parent=self.parentWidget())
        try:
            if dialog.exec():
                self._original = dialog.result_options
                self._show_distribution(self._original)
                self._fit_height()
        finally:
            dialog.deleteLater()

    # Cards and controls

    def _card(self, title: str, caption: str, *controls: QWidget, add: bool = True) -> SimpleCardWidget:
        card = option_card(title, caption, *controls)
        if add:
            self._column.addWidget(card)
        return card

    def _register(self, key: str, widget: QWidget, reader) -> None:
        self._fields[key] = widget
        self._readers[key] = reader

    def _switch(self, key: str, value: bool) -> SwitchButton:
        switch = ResponsiveSwitchButton()
        switch.setOnText(tr("On"))
        switch.setOffText(tr("Off"))
        switch.setChecked(value)
        self._register(key, switch, switch.isChecked)
        return switch

    def _text(self, key: str, value: str, placeholder: str = "", reader=None, *, width: int = ls.FORM_FIELD_WIDTH) -> LineEdit:
        """A one-line field; the reader turns its text into the stored value, which is trimmed by default."""
        edit = LineEdit()
        edit.setText(value)
        edit.setPlaceholderText(placeholder)
        edit.setClearButtonEnabled(True)
        edit.setFixedHeight(ls.CONTROL_HEIGHT)
        if width:
            edit.setFixedWidth(width)
        self._register(key, edit, (lambda: reader(edit.text())) if reader else (lambda: edit.text().strip()))
        return edit

    def _arguments(self, key: str, values, example: str) -> LineEdit:
        return self._text(key, join_arguments(values), tr("For example: {example}").format(example=example),
                          split_arguments)

    def _path_picker(self, key: str, value: str, placeholder: str, kind) -> QWidget:
        """A path field with a browse button; kind is "folder", a file filter, or a function returning either."""
        edit = self._text(key, value, tr(placeholder) if placeholder else "", width=0)
        button = ToolButton(icons.BROWSE)
        button.setFixedSize(ls.CONTROL_HEIGHT, ls.CONTROL_HEIGHT)
        button.setToolTip(tr("Browse..."))
        button.installEventFilter(ToolTipFilter(button))
        button.clicked.connect(lambda: self._browse(edit, kind))
        picker = action_row(edit, button)
        picker.setFixedWidth(ls.FORM_FIELD_WIDTH)
        return picker

    def _browse(self, edit: LineEdit, kind) -> None:
        kind = kind() if callable(kind) else kind
        if kind == "folder":
            path = QFileDialog.getExistingDirectory(self, tr("Select a Folder"), edit.text())
        else:
            path, _ = QFileDialog.getOpenFileName(self, tr("Select File"), edit.text(), tr(kind))
        if path:
            edit.setText(path)

    def _dll_folders_card(self, folders) -> None:
        self.dll_folders = HintListWidget(tr("No folders added; only the Qt kit is searched"))
        self.dll_folders.addItems(list(folders))
        # Folders named by the project's configuration are offered from the arrow beside Add Folder.
        add = SplitPushButton(icons.ADD_EXTERNAL_FOLDER, tr("Add Folder..."))
        menu = RoundMenu(parent=add)
        self.suggest_dll_action = Action(icons.SUGGEST_FOLDERS, tr("Suggested Folders..."), menu)
        # Suggestions are read from the selected project.
        self.suggest_dll_action.setEnabled(bool(self._kind))
        self.suggest_dll_action.triggered.connect(lambda checked=False: self.suggestions_requested.emit())
        menu.addAction(self.suggest_dll_action)
        add.setFlyout(menu)
        self.remove_dll_folder_button = PushButton(icons.REMOVE, tr("Remove"))
        for button in (add.button, self.remove_dll_folder_button):
            compact_buttons(button)
        add.adjustSize()
        add.clicked.connect(self._add_dll_folder)
        self.remove_dll_folder_button.clicked.connect(self._remove_dll_folders)
        self.dll_folders.itemSelectionChanged.connect(
            lambda: self.remove_dll_folder_button.setEnabled(bool(self.dll_folders.selectedItems())))
        self.remove_dll_folder_button.setEnabled(False)
        self._register("dependency_paths", self.dll_folders, self.dependency_folders)
        self._column.addWidget(list_card(
            "Third-party DLL Folders", "Missing DLLs are looked up here and in the Qt kit",
            action_row(add, self.remove_dll_folder_button), self.dll_folders))

    def dependency_folders(self) -> list[str]:
        return [self.dll_folders.item(row).text() for row in range(self.dll_folders.count())]

    def add_dependency_folders(self, paths) -> None:
        for path in paths:
            if path and not self.dll_folders.findItems(path, Qt.MatchFlag.MatchExactly):
                self.dll_folders.addItem(path)

    def _add_dll_folder(self) -> None:
        self.add_dependency_folders([QFileDialog.getExistingDirectory(self, tr("Select a Folder"))])

    def _remove_dll_folders(self) -> None:
        for item in self.dll_folders.selectedItems():
            self.dll_folders.takeItem(self.dll_folders.row(item))

    def _targets_card(self, selected) -> None:
        self.available_targets = HintListWidget(tr("Read the targets to choose which programs to build"))
        # Targets chosen earlier stay listed until the project is read again.
        self._add_targets(selected, selected)
        self.read_targets_button = PushButton(icons.READ_TARGETS, tr("Read Targets"))
        ls.fit_action_width(self.read_targets_button)
        self.read_targets_button.clicked.connect(self._request_targets)
        self._targets_ring = progress_ring()
        self.targets_status = status_label()
        self._column.addWidget(list_card(
            "Build Targets", "Leave all unchecked to build the default program",
            action_row(self._targets_ring, self.read_targets_button), self.available_targets, self.targets_status))
        self.set_targets_status(tr("Previously chosen targets; read again to update the list") if selected
                                else tr("Reading configures the project once without building it"))

    # Targets

    def _add_targets(self, names, checked) -> None:
        self.available_targets.clear()
        for name in names:
            self.available_targets.addItem(checkable_item(name, name in checked))

    def selected_targets(self) -> list[str]:
        return checked_texts(self.available_targets)

    def set_available_targets(self, names) -> None:
        self._add_targets(names, set(self.selected_targets()))
        self.set_targets_status(tr("Targets found: {count}; leave all unchecked for the default").format(count=len(names)))

    def set_targets_loading(self, loading: bool) -> None:
        self.read_targets_button.setDisabled(loading)
        self.yesButton.setDisabled(loading)
        self._targets_ring.setVisible(loading)
        if loading:
            self.set_targets_status(tr("Reading project targets..."))

    def set_targets_status(self, text: str, *, error: bool = False) -> None:
        set_status(self.targets_status, text, error=error)

    def _request_targets(self) -> None:
        try:
            options = self._collect()
        except ValueError as exc:
            self._show_error(str(exc))
            return
        self._show_error("")
        self.targets_requested.emit(options)

    # Saving

    def _collect(self) -> BuildOptions:
        values = self._original.to_dict()
        for key, read in self._readers.items():
            values[key] = read()
        if self.available_targets is not None:
            values["targets"] = self.selected_targets()
        return BuildOptions.from_dict(values)

    def _show_error(self, text: str) -> None:
        self.error_label.setText(error_text(text))
        self.error_label.setVisible(bool(text))
        self._fit_height()

    def validate(self) -> bool:
        try:
            self.result_options = self._collect()
        except ValueError as exc:
            self._show_error(str(exc))
            return False
        return True
