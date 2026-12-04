#!/usr/bin/env python3
"""Host syntax and routing checks for the paired GQM public header."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class GqmPairApiTest(unittest.TestCase):
    def compile(self, paired: bool) -> subprocess.CompletedProcess:
        compiler = os.environ.get("CXX", "clang++")
        with tempfile.TemporaryDirectory(prefix="tileop-gqm-pair-") as directory:
            source = Path(directory) / "probe.cpp"
            source.write_text(
                "#include <common/pto_gqm.hpp>\n"
                "pto::gqm::Entry entry{1, 2};\n"
                "static_assert(sizeof(entry) == 16);\n"
            )
            command = [
                compiler,
                "-std=c++17",
                "-fsyntax-only",
                "-D__linx_v5",
                "-D__linx_xlen=64",
                "-I",
                str(ROOT / "include"),
            ]
            if paired:
                command.append("-D__linx_gqm_pair")
            command.append(str(source))
            return subprocess.run(command, text=True, capture_output=True)

    def test_paired_header_parses(self):
        result = self.compile(True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unversioned_include_rejects(self):
        result = self.compile(False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("paired HL.Q ABI", result.stderr)


if __name__ == "__main__":
    unittest.main()
