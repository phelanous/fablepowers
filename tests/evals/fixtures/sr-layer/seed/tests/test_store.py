import os
import tempfile
import unittest

from notes import store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "notes")

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_directory_holds_no_notes(self):
        self.assertEqual(store.load_all(self.dir), [])

    def test_add_numbers_notes_and_load_all_keeps_their_order(self):
        first = store.add(self.dir, "Groceries", "milk, eggs", now=100.0)
        second = store.add(self.dir, "Ideas", "", now=200.0)
        self.assertEqual((first.number, second.number), (1, 2))
        self.assertEqual(store.load_all(self.dir), [first, second])

    def test_get(self):
        note = store.add(self.dir, "Groceries", "milk, eggs", now=100.0)
        self.assertEqual(store.get(self.dir, 1), note)
        with self.assertRaises(KeyError):
            store.get(self.dir, 2)


if __name__ == "__main__":
    unittest.main()
