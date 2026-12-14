import os
import unittest
from unittest import mock

from notes import config


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.max_title_chars(), 200)
            self.assertEqual(config.max_body_chars(), 10000)
            self.assertTrue(config.notes_dir().endswith(".notes"))

    def test_environment_overrides(self):
        env = {"NOTES_DIR": "/tmp/work", "NOTES_MAX_TITLE": "80", "NOTES_MAX_BODY": "500"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(config.notes_dir(), "/tmp/work")
            self.assertEqual(config.max_title_chars(), 80)
            self.assertEqual(config.max_body_chars(), 500)

    def test_a_bad_number_falls_back_to_the_default(self):
        for bad in ("", "0", "-5", "lots"):
            with mock.patch.dict(os.environ, {"NOTES_MAX_TITLE": bad}, clear=True):
                self.assertEqual(config.max_title_chars(), 200, bad)


if __name__ == "__main__":
    unittest.main()
