import importlib.util
import pathlib
import tempfile
import unittest

JANITOR = pathlib.Path(__file__).resolve().parent.parent / "repo_shape" / "check_repo_shape.py"


def load_janitor():
    spec = importlib.util.spec_from_file_location("check_repo_shape", JANITOR)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {JANITOR}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRepoShape(unittest.TestCase):
    def setUp(self):
        self.mod = load_janitor()

    def test_clean_tree_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "a.py").write_text("x = 1\n")
            self.assertEqual(self.mod.check(tmp), [])

    def test_long_file_is_flagged_with_imperative_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            body = "\n".join(f"x{i} = {i}" for i in range(400))
            (pathlib.Path(tmp) / "big.py").write_text(body)
            errors = self.mod.check(tmp)
            self.assertEqual(len(errors), 1)
            self.assertIn("400 code lines", errors[0])
            self.assertIn("SPLIT", errors[0])

    def test_comments_and_blank_lines_do_not_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            body = "\n".join(["# comment"] * 350 + ["", "x = 1"])
            (pathlib.Path(tmp) / "commented.py").write_text(body)
            self.assertEqual(self.mod.check(tmp), [])

    def test_too_many_files_in_one_directory_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(25):
                (pathlib.Path(tmp) / f"f{i}.py").write_text("x = 1\n")
            errors = self.mod.check(tmp)
            self.assertEqual(len(errors), 1)
            self.assertIn("25 files", errors[0])

    def test_skipped_directories_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            nested = pathlib.Path(tmp) / "node_modules"
            nested.mkdir()
            (nested / "big.py").write_text("\n".join(f"x{i} = 1" for i in range(400)))
            self.assertEqual(self.mod.check(tmp), [])

    def test_non_code_files_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "notes.md").write_text("line\n" * 400)
            self.assertEqual(self.mod.check(tmp), [])


if __name__ == "__main__":
    unittest.main()
