# SPDX-License-Identifier: GPL-3.0-or-later

import ast
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import re
import xml.etree.ElementTree as ET

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QTranslator
from PyQt6.QtWidgets import QApplication, QWidget, QLabel, QAbstractButton
from app.localization import ERROR_FIELDS, ERROR_PATTERNS, ERROR_PREFIXES, error_text
from build.options import BuildOptions
from build.preflight import PreflightIssue, display_issue


class DynamicLocalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.translator = QTranslator()
        self.assertTrue(self.translator.load(str(ROOT / "resource/i18n/zh_CN.qm")))
        self.app.installTranslator(self.translator)
        self.addCleanup(self.app.removeTranslator, self.translator)

    def test_option_errors_translate_dynamic_field_names_and_preserve_values(self):
        with self.assertRaises(ValueError) as raised:
            BuildOptions(package_name="line\nbreak")
        self.assertEqual(error_text(raised.exception), "产物名称必须为单行字符串。")
        self.assertEqual(error_text("smoke_timeout must be between 0.1 and 3600 seconds."), "观察时长（秒）必须介于 0.1 和 3600 秒之间。")
        self.assertEqual(error_text("Invalid configuration: 'CustomConfig'"), "构建模式无效：'CustomConfig'")

    def test_new_dialogs_translate_indirect_action_tuples_and_card_labels(self):
        from UI.ui_project_tools import ProfilesDialog, ToolchainDialog
        from UI.ui_distribution_options import DistributionOptionsDialog
        from qfluentwidgets import ComboBox
        parent = QWidget()
        parent.resize(1180, 800)
        with patch("app.profiles.ProfileStore") as store:
            store.return_value.names.return_value = []
            dialogs = [ProfilesDialog({}, parent=parent), ToolchainDialog([], None, parent=parent),
                       DistributionOptionsDialog(BuildOptions(), parent=parent, kind="deploy")]
        try:
            profile_texts = {widget.text() for widget in dialogs[0].findChildren((QLabel, QAbstractButton))}
            self.assertIn("导入…", profile_texts)
            self.assertNotIn("Import...", profile_texts)
            for dialog in dialogs:
                texts = [widget.text() for widget in dialog.findChildren((QLabel, QAbstractButton)) if widget.text()]
                texts.extend(combo.itemText(index) for combo in dialog.findChildren(ComboBox) for index in range(combo.count()))
                for text in texts:
                    with self.subTest(dialog=type(dialog).__name__, text=text):
                        # Product and Qt module names stay untranslated.
                        self.assertTrue(re.search(r"[\u3400-\u9fff]", text) or text in ("SignTool", "Core", "Widgets", "Quick"), text)
        finally:
            for dialog in dialogs:
                dialog.close()
                dialog.deleteLater()
            parent.deleteLater()

    def test_signature_errors_preserve_paths_and_external_tool_output(self):
        path = r"C:\中文 folder\{app}\my.exe"
        detail = "SignTool Error: fixture detail"
        self.assertEqual(error_text(f"Signing failed for {path}: {detail}"), f"{path} 签名失败：{detail}")
        unknown = "main.cpp:7: error: expected ';'"
        self.assertEqual(error_text(unknown), unknown)
        self.assertEqual(error_text("The Microsoft runtime changed while it was being copied: vcruntime140.dll"), "Microsoft 运行库在复制期间发生更改：vcruntime140.dll")
        self.assertEqual(error_text("Could not read PE imports from fixture.exe: Invalid PE section count"),
                         "无法读取 fixture.exe 的 PE 导入信息：PE 节数量无效")

    def test_indirect_update_model_errors_and_profile_errors_are_translated(self):
        self.assertEqual(error_text("GitHub did not provide a valid installer checksum."), "GitHub 未提供有效的安装包校验值。")
        self.assertEqual(error_text("The profile file is invalid or nested too deeply."), "配置文件无效或嵌套过深。")
        self.assertEqual(error_text("Profile project must be a single-line path."), "配置中的项目必须为单行路径。")

    def test_preflight_templates_translate_without_changing_arguments(self):
        issue = PreflightIssue("error", "runtime.configuration", "unused", template="The selected {configuration} Qt runtime is missing: {core_name}", parameters={"configuration": "Debug", "core_name": "Qt6Cored.dll"})
        self.assertEqual(display_issue(issue, error_text), "缺少所选 Debug Qt 运行库：Qt6Cored.dll")
        self.app.removeTranslator(self.translator)
        self.assertEqual(error_text("package_name must be a single-line string."), "Package Name must be a single-line string.")

    def test_indirect_templates_fields_and_update_errors_are_catalogued(self):
        sources = {message.findtext("source") for message in ET.parse(ROOT / "resource/i18n/zh_CN.ts").iter("message")}
        required = set(ERROR_FIELDS.values()) | {template for _, template in ERROR_PATTERNS} | set(ERROR_PREFIXES.values())
        tree = ast.parse((ROOT / "src/app/updates/models.py").read_text(encoding="utf-8"))
        required.update(node.args[0].value for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ValueError" and node.args and isinstance(node.args[0], ast.Constant))
        self.assertFalse(required - sources, sorted(required - sources))


if __name__ == "__main__":
    unittest.main()
