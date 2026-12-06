"""Tests for trustworthy offline acceptance evidence."""
import unittest
from unittest.mock import patch

from intelligence.uat import working_tree_clean


class UATEvidenceTests(unittest.TestCase):
    @patch("intelligence.uat.git_value", return_value="")
    def test_clean_worktree(self, git_value):
        self.assertTrue(working_tree_clean())
        git_value.assert_called_once_with(
            ["status", "--porcelain", "--untracked-files=normal"]
        )

    @patch("intelligence.uat.git_value", return_value="?? untracked_source.py")
    def test_untracked_source_makes_worktree_dirty(self, _git_value):
        self.assertFalse(working_tree_clean())

    @patch("intelligence.uat.git_value", return_value=" M tracked_source.py")
    def test_modified_source_makes_worktree_dirty(self, _git_value):
        self.assertFalse(working_tree_clean())


if __name__ == "__main__":
    unittest.main()
