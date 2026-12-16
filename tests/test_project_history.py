import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from app import project_history as history


@unittest.skipUnless(shutil.which("git"), "Git is required for project history")
class ProjectHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name) / "ExampleAI"
        self.project.mkdir()
        self.file = self.project / "project.json"
        self.file.write_text("original\r\n", encoding="utf-8", newline="")

    def test_baseline_checkpoint_and_safe_restore(self):
        history.ensure(self.project)
        baseline = history.list_checkpoints(self.project)[0]
        self.assertEqual(baseline["description"], "Initial project baseline")
        self.file.write_text("changed", encoding="utf-8")
        added = self.project / "new.json"
        added.write_text("new", encoding="utf-8")
        commit = history.checkpoint(self.project, "Adjust strategy")
        self.assertEqual(history.list_checkpoints(self.project)[0]["id"], commit)
        self.file.write_text("uncheckpointed", encoding="utf-8")
        with self.assertRaisesRegex(history.HistoryError, "uncheckpointed"):
            history.restore(self.project, baseline["id"])
        self.file.write_text("changed", encoding="utf-8")
        history.restore(self.project, baseline["id"])
        self.assertEqual(self.file.read_bytes(), b"original\r\n")
        self.assertFalse(added.exists())
        with self.assertRaisesRegex(history.HistoryError, "uncheckpointed"):
            history.restore(self.project, commit)
        history.checkpoint(self.project, "Restore baseline")
        self.assertEqual(len(history.list_checkpoints(self.project)), 3)

    def test_existing_repository_and_staged_changes_are_preserved(self):
        subprocess.run(["git", "init", "--quiet", str(self.project)], check=True)
        with self.assertRaisesRegex(history.HistoryError, "not managed"):
            history.ensure(self.project)
        self.assertFalse((self.project / ".git" / "bar-ai-studio-history").exists())

    def test_staged_changes_are_not_overwritten(self):
        history.ensure(self.project)
        baseline = history.list_checkpoints(self.project)[0]["id"]
        self.file.write_text("staged", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.project), "add", "project.json"], check=True)
        with self.assertRaisesRegex(history.HistoryError, "staged changes"):
            history.checkpoint(self.project, "checkpoint")
        result = subprocess.run(["git", "-C", str(self.project), "diff", "--cached", "--name-only"],
                                check=True, capture_output=True, text=True)
        self.assertIn("project.json", result.stdout)
        with self.assertRaisesRegex(history.HistoryError, "uncheckpointed"):
            history.restore(self.project, baseline)

    def test_gitignore_respected_and_colliding_ignored_files_block_restore(self):
        (self.project / ".gitignore").write_text("/runtime/\nprivate.txt\n", encoding="utf-8")
        history.ensure(self.project)
        baseline = history.list_checkpoints(self.project)[0]["id"]

        # Ignored files are excluded from status, diff, and checkpoints, and survive non-colliding restores.
        runtime = self.project / "runtime"
        runtime.mkdir()
        dll = runtime / "SkirmishAI.dll"
        dll.write_bytes(b"binary-dll")
        private = self.project / "private.txt"
        private.write_text("do not overwrite", encoding="utf-8")

        self.assertFalse(history.status_summary(self.project)["dirty"])
        self.assertEqual(history.diff(self.project, names_only=True)["paths"], [])
        with self.assertRaisesRegex(history.HistoryError, "no saved project changes"):
            history.checkpoint(self.project, "Nothing tracked changed")

        self.file.write_text("updated", encoding="utf-8")
        commit = history.checkpoint(self.project, "Update metadata")
        tracked = subprocess.run(["git", "-C", str(self.project), "ls-files"], check=True,
                                 capture_output=True, text=True).stdout.splitlines()
        self.assertNotIn("runtime/SkirmishAI.dll", tracked)
        self.assertNotIn("private.txt", tracked)

        history.restore(self.project, baseline)
        self.assertEqual(self.file.read_bytes(), b"original\r\n")
        self.assertEqual(dll.read_bytes(), b"binary-dll")
        self.assertEqual(private.read_text(encoding="utf-8"), "do not overwrite")
        history.checkpoint(self.project, "Restore baseline")

        # An ignored file colliding with a file tracked in the target checkpoint blocks restore safely.
        (self.project / ".gitignore").write_text("/runtime/\n", encoding="utf-8")
        commit_with_private = history.checkpoint(self.project, "Track private.txt")
        private.unlink()
        (self.project / ".gitignore").write_text("/runtime/\nprivate.txt\n", encoding="utf-8")
        history.checkpoint(self.project, "Remove and ignore private.txt")
        private.write_text("local ignored copy", encoding="utf-8")

        self.assertFalse(history.status_summary(self.project)["dirty"])
        with self.assertRaisesRegex(history.HistoryError, "ignored"):
            history.restore(self.project, commit_with_private)
        self.assertEqual(private.read_text(encoding="utf-8"), "local ignored copy")

        # A directory ignored via /runtime/ also blocks restore if the target commit tracks files under runtime/.
        private.unlink()
        (self.project / ".gitignore").write_text("", encoding="utf-8")
        commit_with_runtime = history.checkpoint(self.project, "Track runtime")
        dll.unlink()
        runtime.rmdir()
        (self.project / ".gitignore").write_text("/runtime/\n", encoding="utf-8")
        history.checkpoint(self.project, "Ignore runtime again")
        runtime.mkdir()
        dll.write_bytes(b"newer-dll")
        with self.assertRaisesRegex(history.HistoryError, "ignored"):
            history.restore(self.project, commit_with_runtime)
        self.assertEqual(dll.read_bytes(), b"newer-dll")

    def test_private_staging_and_tmp_paths_are_excluded(self):
        staging = self.project / "profiles" / "hard" / ".STAGING-abc123" / "cpp"
        staging.mkdir(parents=True)
        staged_file = staging / "main.cpp"
        staged_file.write_text("temp staging", encoding="utf-8")
        tmp_file = self.project / "scratch.tmp"
        tmp_file.write_text("temp file", encoding="utf-8")
        kept = self.project / "keep.tmp.txt"
        kept.write_text("keep me", encoding="utf-8")

        history.ensure(self.project)
        baseline = history.list_checkpoints(self.project)[0]["id"]
        tracked = subprocess.run(["git", "-C", str(self.project), "ls-files"], check=True,
                                 capture_output=True, text=True).stdout.splitlines()
        self.assertIn("keep.tmp.txt", tracked)
        self.assertFalse(any(".staging-" in path.casefold() or path.casefold().endswith(".tmp") for path in tracked))
        self.assertFalse(history.status_summary(self.project)["dirty"])
        self.assertEqual(history.diff(self.project, names_only=True)["paths"], [])

        # Restoring a checkpoint preserves non-colliding staging/tmp files on disk.
        self.file.write_text("v2", encoding="utf-8")
        history.checkpoint(self.project, "Version 2")
        history.restore(self.project, baseline)
        self.assertEqual(staged_file.read_text(encoding="utf-8"), "temp staging")
        self.assertEqual(tmp_file.read_text(encoding="utf-8"), "temp file")

    def test_previously_tracked_file_removed_after_gitignore_still_stages(self):
        runtime = self.project / "runtime"
        runtime.mkdir()
        dll = runtime / "SkirmishAI.dll"
        dll.write_bytes(b"v1")
        history.ensure(self.project)
        (self.project / ".gitignore").write_text("/runtime/\n", encoding="utf-8")
        dll.unlink()
        history.checkpoint(self.project, "Stop tracking runtime DLL")
        tracked = subprocess.run(["git", "-C", str(self.project), "ls-files"], check=True,
                                 capture_output=True, text=True).stdout.splitlines()
        self.assertNotIn("runtime/SkirmishAI.dll", tracked)
        self.assertFalse(history.status_summary(self.project)["dirty"])

    def test_skip_worktree_file_blocks_checkpoint_and_restore(self):
        history.ensure(self.project)
        baseline = history.list_checkpoints(self.project)[0]["id"]
        subprocess.run(["git", "-C", str(self.project), "update-index", "--skip-worktree", "project.json"], check=True)
        self.file.write_text("external edit", encoding="utf-8")
        with self.assertRaisesRegex(history.HistoryError, "skip-worktree"):
            history.checkpoint(self.project, "checkpoint")
        with self.assertRaisesRegex(history.HistoryError, "skip-worktree"):
            history.restore(self.project, baseline)
        self.assertEqual(self.file.read_text(encoding="utf-8"), "external edit")

    def test_restores_deleted_file_without_attribute_line_ending_conversion(self):
        (self.project / ".gitattributes").write_text("* text eol=lf\n", encoding="utf-8")
        history.ensure(self.project)
        baseline = history.list_checkpoints(self.project)[0]["id"]
        self.file.unlink()
        history.checkpoint(self.project, "Remove file")
        history.restore(self.project, baseline)
        self.assertEqual(self.file.read_bytes(), b"original\r\n")

    def test_diff_checkpoints_and_working_files(self):
        history.ensure(self.project)
        baseline = history.list_checkpoints(self.project)[0]["id"]
        self.file.write_text("edited\n", encoding="utf-8")
        commit = history.checkpoint(self.project, "Edit metadata")
        for result in (
            history.diff(self.project, commit=commit),
            history.diff(self.project, base=baseline, commit=commit),
        ):
            self.assertEqual(result["paths"], ["project.json"])
            self.assertIn("+edited", result["patch"])
        (self.project / "new.txt").write_text("untracked\n", encoding="utf-8")
        working = history.diff(self.project)
        self.assertEqual(set(working["paths"]), {"project.json", "new.txt"})
        self.assertIn("+untracked", working["patch"])
        self.assertIn("+original", history.diff(self.project, commit=baseline)["patch"])
        self.assertEqual(history.diff(self.project, names_only=True)["patch"], "")

    def test_diff_refuses_unmanaged_invalid_and_large_output(self):
        with self.assertRaisesRegex(history.HistoryError, "managed"):
            history.diff(self.project)
        history.ensure(self.project)
        for commit in ("HEAD", "0" * 40):
            with self.assertRaises(history.HistoryError):
                history.diff(self.project, commit=commit)
        self.file.write_text("a" * (history.MAX_DIFF_BYTES + 1), encoding="utf-8")
        with self.assertRaisesRegex(history.HistoryError, "size limit"):
            history.diff(self.project)

    def test_read_only_history_does_not_refresh_the_git_index(self):
        history.ensure(self.project)
        index = self.project / ".git" / "index"
        before = index.read_bytes()
        old = self.file.stat().st_mtime
        os.utime(self.file, (old, old - 5))
        self.assertEqual(history.diff(self.project, names_only=True)["paths"], [])
        self.assertFalse(history.status_summary(self.project)["dirty"])
        self.assertEqual(index.read_bytes(), before)

    def test_initial_baseline_skips_git_add_update_until_files_are_tracked(self):
        from unittest.mock import patch

        calls = []
        real_git = history._git

        def spy_git(project, *args, **kwargs):
            calls.append(args)
            return real_git(project, *args, **kwargs)

        with patch("app.project_history._git", side_effect=spy_git):
            history.ensure(self.project)
            self.assertFalse(any(args[:2] == ("add", "--update") for args in calls))
            calls.clear()
            self.file.write_text("changed", encoding="utf-8")
            history.checkpoint(self.project, "Update metadata")
            self.assertTrue(any(args[:2] == ("add", "--update") for args in calls))


if __name__ == "__main__":
    unittest.main()
