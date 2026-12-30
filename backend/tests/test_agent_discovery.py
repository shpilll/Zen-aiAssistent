import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.agent.orchestrator import assistant_events
from app.policy import _issue_owner_context
from test_agent_runtime import Script, call, limits


def discover(*names):
    return call("discover_tools", json.dumps({"names": names}), "d")


def batch(*calls):
    return {"tool_calls": list(calls)}


NOTE = {"actions": [{"operation": "save_note", "data": {"title": "Title", "body": "Body"}}]}
PREVIEW = call("prepare_command", json.dumps(NOTE))


class DiscoveryTests(unittest.TestCase):
    def turn(self, *steps, clarify=True, **options):
        self.model = Script(*steps)
        with patch("app.agent.orchestrator.ScheduleService.get_settings",
                   return_value=(SimpleNamespace(timezone="UTC"), None)), patch("app.agent.preview.acquire_core_lock"):
            events = list(assistant_events("test", self.model, None, None, mode="auto",
                                           context=_issue_owner_context(), clarify=clarify, **options))
        return events[-1][1]

    def tools(self, index):
        return {entry["function"]["name"]: entry["function"]["parameters"]
                for entry in self.model.requests[index][1]}

    def test_date_only_task_needs_no_optional_details(self):
        action = {"operation": "create_task", "data": {"title": "Return books", "due_date": "2027-01-03"}}
        with patch("app.agent.preview._core") as review:
            result = self.turn(batch(call("prepare_command", json.dumps({"actions": [action]}))))
        review.assert_called_once()
        self.assertEqual(result["preview"]["actions"], [action])
        self.assertEqual(len(self.model.requests), 1)
        system = self.model.requests[0][0][0]["content"]
        self.assertIn("due_date", system)
        self.assertIn("optional", system)

    def test_scoped_expansion_and_terminal_preview(self):
        result = self.turn(batch(discover("get_memory", "save_note")), batch(PREVIEW))
        self.assertEqual(result["status"], "preview", result)
        self.assertEqual(result["preview"], NOTE)
        self.assertEqual(set(self.tools(0)), {"ask_clarification", "get_tasks", "get_schedule",
                                              "prepare_command", "discover_tools"})
        self.assertEqual(set(self.tools(1)), set(self.tools(0)) | {"get_memory"})
        self.assertNotIn("save_note", str(self.tools(0)["prepare_command"]))
        self.assertNotIn("save_memory", str(self.tools(1)["prepare_command"]))
        self.turn({"content": "ok"}, clarify=False)
        self.assertNotIn("discover_tools", self.tools(0))
        self.assertIn("get_memory", self.tools(0))

    def test_hidden_and_mixed_calls_cannot_expand_permissions(self):
        for calls, code in [
            ((PREVIEW,), "exact_action_required"),
            ((call("get_memory"),), "tool_not_available"),
            ((discover("save_note"), PREVIEW), "discovery_requires_separate_call"),
            ((discover("approve_proposal"),), "invalid_tool_arguments"),
        ]:
            with self.subTest(code=code):
                result = self.turn(batch(*calls))
                self.assertEqual(result[result["status"]]["code"], code)
                self.assertEqual(result["tools"], [])

    def test_expanded_schemas_charged_before_next_request(self):
        step = batch(discover("save_note", "get_memory"))
        self.assertEqual(self.turn(step, {"content": "ok"})["status"], "answer")
        messages, tools = self.model.requests[1]
        size = len(json.dumps({"messages": messages, "tools": tools}, ensure_ascii=False,
                              separators=(",", ":")).encode())
        result = self.turn(step, {"content": "ok"}, limits=limits(context_bytes=size - 1))
        self.assertEqual(result["error"]["code"], "context_limit")
        self.assertEqual(len(self.model.requests), 1)
