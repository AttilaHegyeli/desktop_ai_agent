"""A risky click asked in the chat: the turn ends, and a plain "yes" clicks without the model."""
import unittest

from desktop_ai_agent.action.confirm import LATER, NO, NeedsConfirmation
from desktop_ai_agent.action.executor import Executor
from desktop_ai_agent.action.registry import ActionRegistry, ActionSpec, Risk
from desktop_ai_agent.core.chat_client import ChatTurn
from desktop_ai_agent.orchestrator.agent_loop import run_task


class Client:
    def __init__(self):
        self.users = []
        self.chats = 0
        self.turns = [ChatTurn(tool_calls=[{"function": {"name": "press", "arguments": {}}}])]

    def add_user(self, text, images=None):
        self.users.append(text)

    def add_tool_result(self, name, content):
        pass

    def chat(self, tools=None, on_chunk=None):
        self.chats += 1
        return self.turns.pop(0) if self.turns else ChatTurn(content="answer")


class TestChatConfirmation(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        self.pressed = 0
        self.answer = LATER

        def press(args):
            if "approved" not in args:
                raise NeedsConfirmation("Send", "send", "mail.example", "refused")
            self.pressed += 1
            return {"clicked": "Send"}

        self.executor = Executor(
            ActionRegistry([ActionSpec("press", "press", Risk.MEDIUM)]),
            {"press": press},
            ask_click=lambda need: self.answer,
        )

    def run_text(self, text):
        return run_task(self.client, self.executor, text)

    def test_the_turn_ends_with_the_question(self):
        result = self.run_text("send it")
        self.assertEqual(result.status, "done")
        self.assertEqual(result.text, 'Click "Send" in mail.example? Reply yes to confirm.')
        self.assertEqual((self.pressed, self.client.chats), (0, 1))

    def test_yes_clicks_without_a_model_round(self):
        self.run_text("send it")
        result = self.run_text("Yes.")
        self.assertEqual((result.status, result.text), ("done", 'Clicked "Send".'))
        self.assertEqual((self.pressed, self.client.chats), (1, 1))
        self.assertIn("Clicked", self.client.users[-1])  # the model learns about it later

    def test_another_message_cancels_it(self):
        self.run_text("send it")
        self.assertEqual(self.run_text("actually no").text, "answer")
        self.run_text("yes")
        self.assertEqual(self.pressed, 0)

    def test_no_in_the_popup_ends_the_task(self):
        self.answer = NO
        result = self.run_text("send it")
        self.assertEqual(result.status, "declined")
        self.assertEqual((self.pressed, self.client.chats), (0, 1))


if __name__ == "__main__":
    unittest.main()
