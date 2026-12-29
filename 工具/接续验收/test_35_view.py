from copy import deepcopy
import os
import unittest

from relay_fixtures import ALPHA, BETA, unique, withheld
from relay_view import BIRCH, PAUSED, PINE, STOPPED, Task, cell_width, narrow_lines, present, sidebar


class ViewContract(unittest.TestCase):
    def test_unique_and_restart(self):
        cwd = os.getcwd()
        for trigger in ("继续", " 接着聊 ", "继续〈晨间清单〉", "继续 晨间清单", " BeGinning ",
                        "CONTINUE", "resume 晨间清单", "  RESUME   day   PLAN  "):
            panel = present(trigger, unique(), [PINE])
            self.assertEqual(panel.current, PINE)
            self.assertIn("晨间清单 · 青松 · Codex", panel.text)
            restored = present(trigger, unique(), deepcopy([PINE])).current
            groups = sidebar([PINE, PINE, STOPPED], restored)
            self.assertEqual(groups, {"青松": ["▶ 晨间清单 · Codex", "  午后核对 · WorkBuddy"]})
        self.assertEqual(os.getcwd(), cwd)

    def test_ambiguity_keyboard_selection_hidden_and_absent(self):
        granted = [PINE, BIRCH]
        result = dict(state="ambiguous", candidates=[ALPHA, BETA])
        for trigger in ("继续", "继续〈晨间清单〉", "Resume Day Plan"):
            with self.assertRaises(ValueError):
                present(trigger, unique(), granted)
            panel = present(trigger, result, granted)
            self.assertIsNone(panel.current)
            self.assertEqual(panel.text.splitlines()[1:], ["1. " + PINE.label, "2. " + BIRCH.label])
            self.assertEqual(panel.select(2, granted), BIRCH)
            for invalid in (0, -1, True, 3):
                with self.assertRaises(ValueError):
                    panel.select(invalid, granted)
            with self.assertRaises(PermissionError):
                panel.select(2, [PINE])
        for invalid in (unique(), dict(result, candidates=[ALPHA, ALPHA]),
                        dict(result, candidates=[ALPHA, STOPPED.metadata()]),
                        dict(result, candidates=[ALPHA, dict(BETA, answer="old")])):
            with self.assertRaises(ValueError):
                present("resume Day Plan", invalid, granted)
        absent = present("继续〈未共享〉", dict(state="none"), granted)
        self.assertIn("确认共享", absent.text)
        self.assertNotIn("青松", absent.text)
        self.assertFalse(absent.choices)

    def test_interrupted_and_long_chinese_title(self):
        long = Task("只有第一条消息尚未完成的演练任务" * 4, "白桦", "Codex")
        for trigger in ("哪些对话中断了", " LIST  Interrupted "):
            result = dict(state="interrupted", candidates=[STOPPED.metadata(), long.metadata()])
            panel = present(trigger, result, [STOPPED, long])
            self.assertIsNone(panel.current)
            self.assertIn("核对", panel.text)
            self.assertEqual(panel.select(2, [long]), long)
            wrapped = list(narrow_lines(panel.text, 18))
            self.assertTrue(all(sum(map(cell_width, row)) <= 18 for row in wrapped))
            self.assertIn(long.label, "".join(wrapped))
            with self.assertRaises(ValueError):
                present(trigger, unique(), [PINE])

    def test_distinct_warning_and_no_fallback(self):
        seen = set()
        for state in PAUSED:
            warning = dict(withheld(), state=state)
            panel = present("继续", warning, [PINE])
            self.assertIsNone(panel.current)
            self.assertIn("核对", panel.text)
            seen.add(panel.text)
            with self.assertRaises(ValueError):
                present("继续", dict(warning, answer="A1"), [PINE])
        self.assertEqual(len(seen), 5)
