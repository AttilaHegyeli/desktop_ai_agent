"""The waiting logic around the popup, with a fake window (no Tk window is opened)."""
import unittest

from desktop_ai_agent.action.confirm import LATER, NO, YES
from desktop_ai_agent.ui.confirm_dialog import ask_on_ui_thread


class Window:
    closed = False

    def destroy(self):
        self.closed = True


class Root:
    def after(self, delay, fn):
        fn()


class TestAsk(unittest.TestCase):
    def ask(self, press=None, stopped=False, timeout=5.0):
        self.window = Window()

        def show(root, question, answer):
            if press:
                answer(press)
            return self.window

        return ask_on_ui_thread(Root(), "Click?", lambda: stopped, timeout=timeout, show=show)

    def test_the_pressed_button_is_returned(self):
        self.assertEqual(self.ask(press=YES), YES)
        self.assertEqual(self.ask(press=NO), NO)

    def test_no_answer_in_time_moves_the_question_to_the_chat(self):
        self.assertEqual(self.ask(timeout=0.2), LATER)
        self.assertTrue(self.window.closed)

    def test_stop_means_no(self):
        self.assertEqual(self.ask(stopped=True), NO)
        self.assertTrue(self.window.closed)


if __name__ == "__main__":
    unittest.main()
