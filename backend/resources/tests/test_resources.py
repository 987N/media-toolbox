import os
import tempfile
import unittest
from pathlib import Path

from backend.resources.hardlinks import Manager, ManagerError
from backend.resources.codes import normalize_code


class ResourceTests(unittest.TestCase):
    def test_hardlink_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, target = root / "source", root / "target"
            source.mkdir()
            target.mkdir()
            (source / "ABC-123").mkdir()
            original = source / "ABC-123" / "video.mp4"
            original.write_bytes(b"video")
            mgr = Manager(source, target, root / "state")
            mgr.scan()
            mgr.confirm("ABC-123")
            linked = target / "ABC-123" / "video.mp4"
            self.assertTrue(os.path.samefile(original, linked))
            mgr.remove_package("ABC-123")
            self.assertTrue(original.exists())
            self.assertFalse(linked.exists())
            mgr.restore_package("ABC-123")
            self.assertTrue(os.path.samefile(original, linked))

    def test_refuse_missing_or_nested_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "nested").mkdir()
            with self.assertRaises(ManagerError):
                Manager(root, root / "nested", root / "state")

    def test_code_validation(self):
        self.assertEqual(normalize_code("abc_123"), "ABC-123")
        with self.assertRaises(ValueError):
            normalize_code("../../secret")


if __name__ == "__main__":
    unittest.main()
