"""Match Gemini's reported model only to the current turn of the current project."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import gemini_turn_model as native


class GeminiTurnModelTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.project = home / "project"
        self.project.mkdir()
        self.session = str(uuid4())
        app = home / ".gemini"
        folder = app / "tmp/project-1"
        chats = folder / "chats"
        chats.mkdir(parents=True)
        (app / "projects.json").write_text(json.dumps({"projects": {str(self.project): "project-1"}}), encoding="utf8")
        self.marker = folder / ".project_root"
        self.marker.write_text(str(self.project), encoding="utf8")
        self.path = chats / ("session-date-" + self.session[:8] + ".jsonl")
        self.add(dict(sessionId=self.session), dict(type="user"), dict(type="gemini", id="old", content="hello", model="old-model"))

    def add(self, *rows):
        with self.path.open("a", encoding="utf8") as out:
            for row in rows:
                out.write(json.dumps(row) + "\n")

    def test_only_current_turn_assistant_text_after_patches_qualifies(self):
        before = native.cursor(self.project, self.session)
        self.assertIsNotNone(before)
        self.add(dict(type="user"), dict(type="gemini", id="new", content="par", model="routed-3.8"),
                 {"$set": {"messages": [dict(type="gemini", id="old", content="hello", model="old-model"),
                                        dict(type="gemini", id="new", content="part", model="routed-3.8")]}},
                 {"$patch": {"updates": [dict(id="new", content="hello")]}})
        self.assertEqual(native.actual_model(self.project, self.session, before, "hello", resumed=True), "routed-3.8")
        self.assertEqual(native.actual_model(self.project, self.session, before, "other", resumed=True), "")
        self.assertEqual(native.actual_model(self.project, self.session, None, "hello", resumed=True), "")

    def test_old_assistant_or_matching_prefix_is_insufficient(self):
        before = native.cursor(self.project, self.session)
        self.add({"$patch": {"updates": [dict(id="old", content="hello")]}})
        self.assertEqual(native.actual_model(self.project, self.session, before, "hello", resumed=True), "")
        different = self.session[:8] + str(uuid4())[8:]
        self.assertIsNone(native.cursor(self.project, different))
        self.marker.write_text(str(self.project.parent), encoding="utf8")
        self.assertIsNone(native.cursor(self.project, self.session))

    def test_changed_session_or_partial_file_is_not_a_model_receipt(self):
        self.assertEqual(native.actual_model(self.project, self.session, None, "hello", resumed=False), "old-model")
        before = native.cursor(self.project, self.session)
        self.add(dict(type="user"), dict(type="gemini", id="new", content="hello", model="new-model"),
                 {"$set": {"sessionId": str(uuid4())}})
        self.assertEqual(native.actual_model(self.project, self.session, before, "hello", resumed=True), "")
        with self.path.open("ab") as stream:
            stream.write(b"{")
        self.assertEqual(native.actual_model(self.project, self.session, None, "hello", resumed=False), "")


if __name__ == "__main__":
    unittest.main()

