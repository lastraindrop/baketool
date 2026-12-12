
"""Automation tool integration tests."""
import os
import sys
import tempfile
import unittest

from ..automation import multi_version_test


class SuiteAutomationTools(unittest.TestCase):
    """Tests for CLI and cross-version automation helpers."""

    def _plat(self, *paths):
        """Return platform-appropriate paths (Unix-style on Linux)."""
        if sys.platform == "win32":
            return list(paths)
        return ["/" + p.split(":")[-1].lstrip("\\").replace("\\", "/") for p in paths]

    def test_load_blender_paths_merges_sources_and_dedupes(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False, encoding="utf-8"
        ) as handle:
            handle.write("\n".join(self._plat(
                r"D:\B\blender.exe",
                r"E:\C\blender.exe",
            )))
            paths_file = handle.name

        try:
            sep = os.pathsep
            expected = self._plat(
                r"C:\A\blender.exe",
                r"Z:\Extra\blender.exe",
                r"D:\B\blender.exe",
                r"E:\C\blender.exe",
            )
            env = {
                "BLENDER_PATHS": sep.join(self._plat(
                    r"C:\A\blender.exe",
                    r"D:\B\blender.exe",
                )),
                "BLENDER_PATHS_FILE": "",
            }
            paths = multi_version_test.load_blender_paths(
                extra_paths=self._plat(
                    r"C:\A\blender.exe",
                    r"Z:\Extra\blender.exe",
                ),
                paths_file=paths_file,
                env=env,
            )
            self.assertEqual(paths[:4], expected)
        finally:
            os.remove(paths_file)

    def test_build_cli_command_passes_suite_category_and_json(self):
        command = multi_version_test.build_cli_command(
            "X:\\Blender\\blender.exe",
            suite="preset",
            category="core",
            verification=False,
            json_output="report.json",
        )
        self.assertIn("--background", command)
        self.assertIn("--factory-startup", command)
        self.assertIn("--python", command)
        self.assertIn("--suite", command)
        self.assertIn("preset", command)
        self.assertIn("--category", command)
        self.assertIn("core", command)
        self.assertEqual(command[-2:], ["--json", "report.json"])

    def test_summarize_cli_result_prefers_json_report(self):
        self.assertFalse(multi_version_test.summarize_cli_result(
            0, "", {"summary": {"total": 4, "failures": 0, "errors": 0, "skipped": 4}}
        )[0])
        # Case 1: Success scenario
        success, reason = multi_version_test.summarize_cli_result(
            0, "", {"summary": {"total": 4, "failures": 0, "errors": 0}}
        )
        self.assertTrue(success, f"Expected success but got reason='{reason}'")
        self.assertEqual(reason, "ok", f"Expected 'ok' but got '{reason}'")

        # Case 2: Failure scenario (returncode=1, failures=1)
        success, reason = multi_version_test.summarize_cli_result(
            1, "", {"summary": {"total": 4, "failures": 1, "errors": 0}}
        )
        self.assertFalse(success, f"Expected failure but got success=True, reason='{reason}'")
        self.assertEqual(reason, "test_fail", f"Expected 'test_fail' but got '{reason}'")

        # Case 3: Runner error (no parsed_report, no markers in stdout)
        success, reason = multi_version_test.summarize_cli_result(
            1, "No markers here", None
        )
        self.assertFalse(success)
        self.assertEqual(reason, "runner_error", f"Expected 'runner_error' but got '{reason}'")


if __name__ == "__main__":
    unittest.main()
