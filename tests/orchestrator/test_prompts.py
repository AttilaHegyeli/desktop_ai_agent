import unittest

from desktop_ai_agent.action.registry import build_default_registry
from desktop_ai_agent.core.chat_client import ChatClient
from desktop_ai_agent.orchestrator.prompts import (
    DESKTOP_AGENT_PROMPT,
    LOCAL_GEMMA_EXTRAS,
    SYSTEM_PROMPT,
    system_prompt_for,
)


# Tools named in the prompt for routing; everything else comes from the registry only.
_NAMED_IN_PROMPT = frozenset(
    {
        "provide_script", "web_search", "web_open", "screenshot", "list_elements", "move_mouse",
        "click", "type_text", "wait", "window_control", "browser_read", "site_map", "scroll",
    }
)


class TestSystemPrompt(unittest.TestCase):
    def test_tool_named_in_prompt_really_exists(self):
        names = build_default_registry().names()
        for name in _NAMED_IN_PROMPT:
            self.assertIn(name, SYSTEM_PROMPT)
            self.assertIn(name, names)

    def test_contains_the_offer_question(self):
        self.assertIn("Do you want a script for it?", SYSTEM_PROMPT)

    def test_requires_try_list_when_blocked(self):
        self.assertIn("try-list", SYSTEM_PROMPT)
        self.assertIn("lack access", SYSTEM_PROMPT)

    def test_has_the_numbered_rules(self):
        for n in range(1, 16):
            self.assertIn(f"\n{n}. ", SYSTEM_PROMPT)

    def test_retakes_a_screenshot_while_an_app_is_loading(self):
        self.assertIn("\n21. ", SYSTEM_PROMPT)
        self.assertIn("screenshot again, at most twice", SYSTEM_PROMPT)

    def test_never_clicks_a_name_that_does_not_match(self):
        self.assertIn("Never click an element whose name does not match the request", SYSTEM_PROMPT)

    def test_window_tasks_use_window_control_and_never_choose_for_the_user(self):
        self.assertIn("\n22. For window tasks", SYSTEM_PROMPT)
        self.assertIn("never choose for them", SYSTEM_PROMPT)
        self.assertNotIn("click its taskbar button", SYSTEM_PROMPT)

    def test_vision_is_primary_tool_guidance(self):
        self.assertIn("strongest tool is vision", SYSTEM_PROMPT)
        self.assertIn("Prefer screenshot", SYSTEM_PROMPT)

    def test_asks_for_short_scannable_replies(self):
        self.assertIn("short and scannable", SYSTEM_PROMPT)

    def test_prompt_does_not_duplicate_the_tool_list(self):
        # Only routing-critical tools are referenced by name.
        for name in build_default_registry().names():
            if name not in _NAMED_IN_PROMPT:
                self.assertNotIn(name, SYSTEM_PROMPT)

    def test_chat_client_sends_it_first_and_keeps_it_after_clear(self):
        c = ChatClient("m", system=SYSTEM_PROMPT)
        c.add_user("hi")
        c.clear()
        self.assertEqual(c.messages, [{"role": "system", "content": SYSTEM_PROMPT}])

    def test_system_prompt_for_splits_local_and_api(self):
        self.assertEqual(system_prompt_for("local"), SYSTEM_PROMPT)
        self.assertEqual(system_prompt_for("openrouter"), DESKTOP_AGENT_PROMPT)
        self.assertIn("Local-model extras", LOCAL_GEMMA_EXTRAS)
        self.assertNotIn("Local-model extras", DESKTOP_AGENT_PROMPT)


if __name__ == "__main__":
    unittest.main()


class TestRiskyClicks(unittest.TestCase):
    def test_sending_only_when_asked_and_the_app_confirms(self):
        self.assertIn("You never log in", SYSTEM_PROMPT)
        self.assertIn("only when the user asked for exactly that", SYSTEM_PROMPT)
        self.assertIn("the app asks them to confirm", SYSTEM_PROMPT)
        self.assertIn("writing or composing is not sending", SYSTEM_PROMPT)
        self.assertIn("do not click other things to look for it", SYSTEM_PROMPT)
