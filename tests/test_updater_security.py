# SPDX-License-Identifier: GPL-3.0-or-later
"""Execute the real C# parser/ZIP guards without its GUI or installer entrypoint."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


@unittest.skipUnless(os.name == "nt" and CSC.is_file(), "requires the Windows .NET Framework compiler")
class UpdaterSecurityTests(unittest.TestCase):
    def test_real_helper_rejects_adversarial_paths_manifests_and_archives(self):
        with tempfile.TemporaryDirectory(prefix="updater-security-") as directory:
            work = Path(directory)
            executable = work / "probe.exe"
            command = [str(CSC), "/nologo", "/target:exe", "/platform:x64", "/main:ReleaseSecurityProbe",
                       f"/out:{executable}", "/reference:System.Web.Extensions.dll", "/reference:System.Core.dll",
                       "/reference:System.IO.Compression.dll", "/reference:System.IO.Compression.FileSystem.dll",
                       "/reference:System.Windows.Forms.dll", str(ROOT / "packaging/updater/Program.cs"),
                       str(ROOT / "tests/updater_security_probe.cs")]
            compiled = subprocess.run(command, capture_output=True, text=True, timeout=30,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            result = subprocess.run([str(executable), str(work / "fixtures")], capture_output=True, text=True,
                                    timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            data = json.loads(result.stdout)
            self.assertGreaterEqual(data["passed"], 50)
            self.assertEqual(len(data["checks"]), data["passed"])
            self.assertIn("zip-traversal-preserves-app", data["checks"])
            self.assertIn("zip-bad-hash-preserves-app", data["checks"])


if __name__ == "__main__":
    unittest.main()
