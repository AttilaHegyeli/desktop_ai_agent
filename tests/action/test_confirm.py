"""Risky clicks: ask the user, then click only on a yes. Windows and the browser are faked."""
import unittest
from unittest import mock

from desktop_ai_agent.action import executor as executor_mod
from desktop_ai_agent.action.confirm import LATER, NO, PENDING_SECONDS, YES, is_confirmation
from desktop_ai_agent.action.tools import page_control, ui_control
from desktop_ai_agent.input.ui_elements import UiElement

from . import test_page_control as page_tests
from . import test_ui_control as ui_tests

DELETE = UiElement(6, "Delete file", "Button", "New tab - Microsoft Edge", 500, 500, 600, 530, ui_tests.EDGE)


class Desktop(ui_tests.Case):
    def setUp(self):
        super().setUp()
        self.screen.append(DELETE)
        self.answer = YES
        self.asked = []
        self.focused = []
        self.time = 0.0
        patcher = mock.patch.object(ui_control, "_bring_to_front", side_effect=self.focused.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.executor = executor_mod.default_executor(ask_click=self.ask)
        self.executor._clock = lambda: self.time
        ui_control.list_elements()

    def ask(self, need):
        self.asked.append(need.question)
        return self.answer

    def click(self, element=6):
        (result,) = self.executor.run([{"name": "click", "arguments": {"element": element}}])
        return result


class TestPopup(Desktop):
    def test_yes_clicks_once(self):
        result = self.click()
        self.assertEqual(result.status, "executed")
        self.assertEqual(self.asked, ['Click "Delete file" in New tab - Microsoft Edge?'])
        self.assertEqual(self.clicks, [((550, 515), "left")])
        self.assertEqual(self.focused, [ui_tests.EDGE])  # the window is brought back first

    def test_no_does_not_click(self):
        self.answer = NO
        self.assertEqual(self.click().status, "declined")
        self.assertEqual(self.clicks, [])
        self.assertIsNone(self.executor.pending)

    def test_an_unknown_answer_or_a_broken_popup_is_a_no(self):
        for ask in (lambda need: True, lambda need: 1 / 0):
            self.executor.ask_click = ask
            self.assertEqual(self.click().status, "declined")
        self.assertEqual(self.clicks, [])

    def test_with_nobody_to_ask_the_click_is_refused(self):
        self.executor.ask_click = None
        result = self.click()
        self.assertEqual(result.status, "error")
        self.assertIn("PermissionError: 'Delete file' looks risky", result.error)
        self.assertEqual(self.clicks, [])

    def test_a_slow_answer_does_not_expire_the_list(self):
        def slow(need):
            self.now += ui_control.MAX_AGE_SECONDS + 5
            return YES

        self.executor.ask_click = slow
        self.assertEqual(self.click().status, "executed")

    def test_a_target_that_disappeared_is_not_clicked(self):
        def vanish(need):
            self.screen.remove(DELETE)
            return YES

        self.executor.ask_click = vanish
        result = self.click()
        self.assertEqual(result.status, "error")
        self.assertIn("moved, closed or is now hidden", result.error)
        self.assertEqual(self.clicks, [])

    def test_ordinary_clicks_do_not_ask(self):
        self.assertEqual(self.click(3).status, "executed")
        self.assertEqual(self.asked, [])

    def test_the_model_cannot_pass_an_approval(self):
        (result,) = self.executor.run(
            [{"name": "click", "arguments": {"element": 6, "approved": True}}]
        )
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.clicks, [])


class TestAskedInTheChat(Desktop):
    def setUp(self):
        super().setUp()
        self.answer = LATER

    def test_nothing_is_clicked_until_the_yes(self):
        self.assertEqual(self.click().status, "confirm")
        self.assertEqual(self.clicks, [])
        pending = self.executor.take_pending()
        self.assertEqual(self.executor.run_pending(pending).status, "executed")
        self.assertEqual(len(self.clicks), 1)
        self.assertIsNone(self.executor.take_pending())  # one yes, one click

    def test_the_question_expires(self):
        self.click()
        self.time += PENDING_SECONDS + 1
        self.assertIsNone(self.executor.take_pending())

    def test_only_a_whole_yes_or_confirm_counts(self):
        for text in ("yes", "Yes.", " confirm! ", "CONFIRM"):
            self.assertTrue(is_confirmation(text), text)
        for text in ("yes but wait", "ok", "no", "", "do not confirm"):
            self.assertFalse(is_confirmation(text), text)


class TestWebPage(page_tests.Case):
    def test_yes_allows_only_the_same_page_element_and_word(self):
        self.page.risky["e4"] = "send"
        element = self.element("e4", "Send")
        with self.assertRaises(PermissionError) as caught:
            page_control.click(element)
        need = caught.exception
        self.assertEqual((need.name, need.word), ("Send", "send"))

        self.page.risky["e4"] = "delete"  # the element turned into something else
        with self.assertRaises(PermissionError):
            page_control.click(element, approved=need)
        self.page.risky["e4"] = "send"
        url, self.page.url = self.page.url, "https://example.com/elsewhere"
        with self.assertRaisesRegex(LookupError, "page changed"):
            page_control.click(element, approved=need)
        self.assertNotIn(("click", "e4", "left"), self.page.log)

        self.page.url = url
        page_control.click(element, approved=need)
        self.assertIn(("click", "e4", "left"), self.page.log)


if __name__ == "__main__":
    unittest.main()
