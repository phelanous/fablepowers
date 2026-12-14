import datetime
import json
import os
import tempfile
import unittest

from notes import store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_no_file_means_no_notes(self):
        self.assertEqual(store.load(self.dir), [])

    def test_add_then_load(self):
        when = datetime.datetime(2026, 3, 5, 9, 30, 0)
        store.add(self.dir, "Groceries", "milk, eggs", now=when)
        store.add(self.dir, "Call Sam", now=when)
        notes = store.load(self.dir)
        self.assertEqual([(n.id, n.title, n.body) for n in notes],
                         [(1, "Groceries", "milk, eggs"), (2, "Call Sam", "")])
        self.assertEqual(notes[0].created, "2026-03-05T09:30:00")

    def test_file_is_a_json_list(self):
        store.add(self.dir, "Café", now=datetime.datetime(2026, 3, 5))
        with open(os.path.join(self.dir, "notes.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data, [{"id": 1, "title": "Café", "body": "", "created": "2026-03-05T00:00:00"}])

    def test_get(self):
        store.add(self.dir, "One")
        self.assertEqual(store.get(self.dir, 1).title, "One")
        self.assertIsNone(store.get(self.dir, 2))


if __name__ == "__main__":
    unittest.main()
