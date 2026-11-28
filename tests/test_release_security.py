# SPDX-License-Identifier: GPL-3.0-or-later
"""Release checks for resource ancestry, exported secrets and report markup."""

import json
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.task_logs import TaskLog
from build.paths import resource_source
from deployment.reports import redact_metadata, sanitize_text, write_report
from deployment.pe import _delay_imports, _pe_imports, read_pe_dependencies


class ReleaseSecurityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_external_files_and_folders_reject_redirecting_ancestors_before_resolving(self):
        parent = self.root / "source"
        parent.mkdir()
        source = parent / "data.txt"
        source.write_text("trusted test fixture", encoding="utf-8")
        original = Path.lstat
        for path in (source, parent):
            # Keep the selected entry ordinary and redirect an ancestor only.
            linked = parent if path == source else self.root
            for tag in (0xA0000003, 0xA000000C, 0x80001234):
                def status(candidate, *args, **kwargs):
                    info = original(candidate, *args, **kwargs)
                    if candidate == linked:
                        return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400,
                                               st_reparse_tag=tag)
                    return info
                with self.subTest(source=path.name, tag=hex(tag)), patch.object(Path, "lstat", status):
                    with self.assertRaisesRegex(ValueError, "unsupported reparse"):
                        resource_source({"Source": str(path), "Destination": "/data"})

    def test_external_resources_keep_known_nonredirecting_cloud_ancestors(self):
        folder = self.root / "cloud"
        folder.mkdir()
        source = folder / "data.txt"
        source.write_text("cloud fixture", encoding="utf-8")
        original = Path.lstat
        allowed = [0x9000001A + (number << 12) for number in range(16)] + [0x9000001C, 0x80000017, 0x80000013]
        for tag in allowed:
            def status(candidate, *args, **kwargs):
                info = original(candidate, *args, **kwargs)
                if candidate == folder:
                    return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400,
                                           st_reparse_tag=tag)
                return info
            with self.subTest(tag=hex(tag)), patch.object(Path, "lstat", status):
                self.assertEqual(resource_source({"Source": str(source), "Destination": "/data"}), source)

    def test_report_markup_is_escaped_and_does_not_overwrite_project_files(self):
        (self.root / "project.txt").write_text("project bytes", encoding="utf-8")
        existing = self.root / "QtPackageTool-report.json"
        existing.write_text("project-supplied report", encoding="utf-8")
        payload = '<script>alert("synthetic")</script>'
        report = write_report(self.root, {"caption": payload}, diagnostics=[
            {"severity": payload, "message": payload, "source": payload, "destination": "project.txt"}])
        self.assertNotEqual(report, existing)
        self.assertEqual(existing.read_text(encoding="utf-8"), "project-supplied report")
        markup = report.with_suffix(".html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", markup)
        self.assertIn("&lt;script&gt;", markup)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["metadata"]["caption"], payload)

    def test_all_secret_query_key_forms_are_redacted_in_metadata_and_split_logs(self):
        names = ("password", "passwd", "credentials", "Authorization", "access_token", "api_key_hint",
                 "api%5Fkey", "%61uthorization", "X-Amz-Credential")
        for index, name in enumerate(names):
            secret = "release-canary-" + str(index)
            source = f"https://example.invalid/?{name}={secret}&build=release"
            with self.subTest(key=name):
                sanitized = sanitize_text(source)
                self.assertNotIn(secret, sanitized)
                self.assertIn(f"?{name}=[redacted]&build=release", sanitized)
                self.assertNotIn(secret, repr(redact_metadata({"endpoint": source})))
                task = TaskLog(self.root)
                self.addCleanup(task.close)
                split = source.index("=") + 5
                task.write(source[:split])
                task.write(source[split:] + "\n")
                task.close()
                self.assertNotIn(secret, task.path.read_text(encoding="utf-8"))

    def test_secret_query_values_with_spaces_stop_at_the_next_option(self):
        source = "https://example.invalid/?authorization=Bearer release-canary --mode Release"
        result = sanitize_text(source)
        self.assertNotIn("release-canary", result)
        self.assertIn(" --mode Release", result)

    def test_secret_query_in_a_public_redirect_value_is_also_redacted(self):
        source = "https://example.invalid/?redirect=https://inner.invalid/?authorization=release-canary&build=release"
        result = sanitize_text(source)
        self.assertNotIn("release-canary", result)
        self.assertIn("?redirect=https://inner.invalid/?authorization=[redacted]&build=release", result)

    def test_adversarial_long_log_lines_finish_within_a_bounded_child_process(self):
        code = f"import sys;sys.path.insert(0,{str(ROOT / 'src')!r})\n" + '''
from deployment.reports import sanitize_text
for source in ('a'*32768, '?'*32768, '-'*32768+' --token=release-canary',
               '.'*32768+' password=release-canary', '?redirect='*2048+'?token=release-canary',
               '?token='*2048+'release-canary'):
    result = sanitize_text(source)
    assert 'release-canary' not in result
print('6 bounded long-line vectors passed')
'''
        result = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_public_query_parameters_are_preserved(self):
        source = "https://example.invalid/?project=public%20project&version=1.1.0&format=zip"
        self.assertEqual(sanitize_text(source), source)

    def test_pe_section_count_is_rejected_before_expanding_invalid_tables(self):
        image = bytearray(0x1600)
        image[:2] = b"MZ"
        struct.pack_into("<I", image, 0x3C, 0x80)
        image[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", image, 0x84, 0x8664, 96, 0, 0, 0, 240, 0)
        struct.pack_into("<H", image, 0x98, 0x20B)
        struct.pack_into("<I", image, 0x98 + 108, 16)
        self.assertEqual(_pe_imports(image), (0x8664, []))
        self.assertEqual(_delay_imports(image), [])
        binary = self.root / "malformed.exe"
        for count in (97, 65535):
            struct.pack_into("<H", image, 0x86, count)
            binary.write_bytes(image)
            with self.subTest(count=count):
                for reader in (_pe_imports, _delay_imports):
                    with self.assertRaisesRegex(ValueError, "Invalid PE section count"):
                        reader(image)
                with self.assertRaisesRegex(ValueError, "Invalid PE section count"):
                    read_pe_dependencies(binary)


if __name__ == "__main__":
    unittest.main()
