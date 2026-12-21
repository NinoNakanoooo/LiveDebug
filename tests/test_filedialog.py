import unittest

from live_debug.filedialog_theme import _human_size, match_patterns


class FileDialogHelpers(unittest.TestCase):
    def test_patterns(self):
        self.assertTrue(match_patterns("a.elf", "*.elf *.axf"))
        self.assertTrue(match_patterns("B.AXF", "*.elf *.axf"))
        self.assertFalse(match_patterns("a.stl", "*.elf *.axf"))
        self.assertTrue(match_patterns("a.stl", "*.*"))
        self.assertTrue(match_patterns("a.bin", "*"))
        self.assertTrue(match_patterns("abc.log", "abc*"))

    def test_human_size(self):
        self.assertEqual(_human_size(512), "512 B")
        self.assertEqual(_human_size(2048), "2 KB")
        self.assertEqual(_human_size(5 * 1024 * 1024), "5.0 MB")


if __name__ == "__main__":
    unittest.main()
