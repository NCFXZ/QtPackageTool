# SPDX-License-Identifier: GPL-3.0-or-later
"""Distribution settings, opened from the advanced options and built from the same cards."""

from UI.ui_motion import ComboBox

from app.localization import tr
from deployment.signing import PASSWORD_VARIABLE
from UI.ui_build_options import BuildOptionsDialog, SecondsSpinBox, set_caption
from UI import ui_layout_settings as ls

MAX_TIMEOUT = 604800
RUNTIME_POLICIES = (("external", "Require Installed Runtime"), ("redist", "Bundle Official Redistributable"),
                    ("app-local", "App-local Runtime"))


def comma_list(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


class DistributionOptionsDialog(BuildOptionsDialog):
    """
    Package contents, runtime, installer, signing and time limits. Installer settings only appear for the
    installer format, and settings that depend on another one appear under it once they apply.
    """

    TITLE = "Distribution Options"
    NOTE = "Takes effect once the advanced options are saved"
    ACCEPT_TEXT = "OK"
    PROJECT_TOOLS = False

    def _sections(self, options, targets, presets) -> None:
        self._contents_section(options)
        self._runtime_section(options)
        if options.output_format == "inno":
            self._installer_section(options)
        self._signing_section(options)
        self._section("Time Limits")
        for key, title, caption in (
            ("stage_timeout", "Stage Timeout (seconds)", "Limit for each build or deployment step"),
            ("total_timeout", "Total Timeout (seconds)", "Limit for the whole packaging run"),
            ("installer_timeout", "Installer Timeout (seconds)", "Limit for Inno Setup and SignTool"),
        ):
            seconds = SecondsSpinBox(0, MAX_TIMEOUT, getattr(options, key), decimals=1)
            seconds.setSpecialValueText(tr("No limit"))
            self._register(key, seconds, seconds.value)
            self._card(title, caption, seconds)

    def _contents_section(self, options) -> None:
        self._section("Package Contents")
        skip = self._switch("no_translations", options.no_translations)
        self._card("Skip Qt Translations", "Leave out the translations of Qt's own texts", skip)
        # Choosing languages and skipping translations cannot be combined.
        languages = self._nested(self._card(
            "Qt Translation Languages", "Comma-separated language codes; empty keeps the default",
            self._text("translation_languages", ", ".join(options.translation_languages),
                       tr("For example: {example}").format(example="zh_CN, en"), comma_list), add=False))
        self._show_when(skip, languages, False)
        self._card("Skip Software OpenGL", "Leave out opengl32sw.dll, used where no OpenGL driver is installed",
                   self._switch("no_opengl_sw", options.no_opengl_sw))
        self._card("Skip System D3D Compiler", "Leave out the Direct3D shader compiler d3dcompiler_*.dll",
                   self._switch("no_system_d3d_compiler", options.no_system_d3d_compiler))
        self._card("Exclude Files", "Package-relative patterns separated by spaces; quote patterns with spaces",
                   self._arguments("exclude_patterns", options.exclude_patterns, "*.exp docs/*.tmp"))
        self._card("Archive Debug Symbols", "Move PDB files out of the package into a separate archive",
                   self._switch("archive_symbols", options.archive_symbols))

    def _runtime_section(self, options) -> None:
        self._section("Runtime")
        policy = ComboBox()
        for value, label in RUNTIME_POLICIES:
            policy.addItem(tr(label), userData=value)
        policy.setCurrentIndex(max(0, policy.findData(options.runtime_policy)))
        policy.setFixedSize(ls.FORM_FIELD_WIDTH, ls.CONTROL_HEIGHT)
        self._register("runtime_policy", policy, policy.currentData)
        self._card("Compiler Runtime", "Choose how the target computer receives the runtime", policy)
        # The official installer is a program; app-local copies come from a Visual Studio folder.
        picker = self._path_picker("runtime_redist", options.runtime_redist, "", lambda: (
            "folder" if policy.currentData() == "app-local" else "Programs (*.exe);;All Files (*)"))
        source = self._card("Runtime Source", "", picker, add=False)
        sources = self._nested(source)

        def show_source(*, animate: bool = True) -> None:
            value = policy.currentData()
            if value == "redist":
                caption, placeholder = tr("Official Microsoft Visual C++ Redistributable installer"), tr("Required")
            else:
                caption, placeholder = tr("Visual Studio Redist CRT folder"), tr("Detected automatically")
            set_caption(source.caption_label, caption)
            self._fields["runtime_redist"].setPlaceholderText(placeholder)
            sources.setExpanded(value != "external", animate=animate)
            if animate:
                # Switching between the two visible policies can also change
                # a wrapped caption's height, without starting a reveal.
                self._fit_height()

        show_source(animate=False)
        policy.currentIndexChanged.connect(lambda: show_source())

    def _installer_section(self, options) -> None:
        self._section("Installer")
        self._card("Installer Application ID", "A fixed GUID preserves the upgrade identity when the name changes",
                   self._text("installer_app_id", options.installer_app_id, tr("Derived from the package name")))
        self._card("Publisher", "Publisher shown by the user-project installer", self._text("publisher", options.publisher))
        self._card("Installer Languages", "Comma-separated Inno language names",
                   self._text("installer_languages", ", ".join(options.installer_languages),
                              tr("For example: {example}").format(example="english, chinesesimp"), comma_list))
        self._card("Installer Icon", "Icon shown by the installer",
                   self._path_picker("installer_icon", options.installer_icon, "Not used", "Icon Files (*.ico);;All Files (*)"))
        self._card("License File", "Shown for acceptance before installing",
                   self._path_picker("license_file", options.license_file, "Not used",
                                     "License Files (*.txt *.rtf);;All Files (*)"))
        self._card("Desktop Shortcut", "Also create a shortcut on the desktop",
                   self._switch("desktop_shortcut", options.desktop_shortcut))

    def _signing_section(self, options) -> None:
        self._section("Code Signing")
        certificate = self._card("Signing Certificate File", "", self._path_picker(
            "sign_certificate", options.sign_certificate, "Not used", "Certificate Files (*.pfx *.p12);;All Files (*)"))
        # Zero-width spaces let the long variable name wrap at its underscores instead of widening the card.
        set_caption(certificate.caption_label, tr("PFX file; its password is read from {variable}").format(
            variable=PASSWORD_VARIABLE.replace("_", "_​")))
        self._card("Signing Certificate Thumbprint", "Use a certificate from the current user's certificate store",
                   self._text("sign_thumbprint", options.sign_thumbprint, tr("Not used")))
        self._card("Timestamp Server", "Optional HTTPS timestamp server",
                   self._text("sign_timestamp", options.sign_timestamp, tr("Not used")))
        self._card("SignTool", "Empty uses signtool.exe from the Windows SDK",
                   self._path_picker("sign_tool", options.sign_tool, "Detected automatically",
                                     "SignTool (signtool.exe);;Programs (*.exe)"))
