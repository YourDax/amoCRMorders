import unittest

from kids_lists import count_kids
from max_chat import MaxChat, _Message


class MaxReplyLists(unittest.TestCase):
    def setUp(self):
        self.chat = MaxChat(None)
        self.chat.warnings = []

    def test_prefers_ordinary_message_and_marks_reply_only_list(self):
        original = "2А\n1. Иванов Иван"
        ignored_reply = "2А\n1. Петров Пётр"
        fallback = "2Б\n1. Сидорова Анна"
        lists = self.chat._finish_lists([
            _Message(original, False),
            _Message(ignored_reply, True),
            _Message(fallback, True),
        ], {"2а", "2б"})

        self.assertEqual(lists["2а"], original)
        self.assertEqual(lists["2б"], "Скопирован ответ на сообщение из MAX.\n\n" + fallback)
        self.assertEqual(count_kids(lists["2б"], {"2б"}), 1)
        self.assertEqual(self.chat.warnings, [])

    def test_does_not_join_unrelated_replies_or_copy_acknowledgements(self):
        lists = self.chat._finish_lists([
            _Message("2А", True),
            _Message("1. Иванов Иван", True),
            _Message("2Б: спасибо, всё верно", True),
        ], {"2а", "2б"})

        self.assertEqual(lists, {})
