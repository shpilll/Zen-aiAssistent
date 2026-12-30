import unittest

from pydantic import ValidationError

from app.agent import preview


TASK = {"operation": "create_task", "data": {"title": "Sample"}}
PLAN = {"operation": "generate_daily_plan", "local_date": "2027-01-01"}


class PreviewOperationsTests(unittest.TestCase):
    def test_subset_matches_full_types_and_excludes_other_operations(self):
        tool = preview.preview_tool(None, None, None, operations=frozenset({"create_task"}))
        full = preview.PrepareCommand(actions=[TASK, PLAN])
        self.assertEqual(tool.arguments(actions=[TASK]).actions, full.actions[:1])
        self.assertEqual(len(tool.arguments(actions=[TASK] * 8).actions), 8)
        definitions = tool.schema("prepare_command")["function"]["parameters"]["$defs"]
        self.assertIn("TaskData", definitions)
        self.assertNotIn(type(full.actions[1]).__name__, definitions)
        for values in ({"actions": []}, {"actions": [TASK] * 9}, {"actions": [TASK], "extra": 1},
                       {"actions": [TASK, PLAN]}, {"actions": [dict(TASK, data={})]}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                tool.arguments.model_validate(values)
        with self.assertRaises(ValidationError):
            tool.execute(full, budget=None)

    def test_multiple_operations_are_discriminated_and_discoverable(self):
        operations = frozenset({"create_task", "generate_daily_plan"})
        tool = preview.preview_tool(None, None, None, operations=operations)
        self.assertEqual(tool.arguments(actions=[TASK, PLAN]).actions,
                         preview.PrepareCommand(actions=[TASK, PLAN]).actions)
        for model, names in ((tool.arguments, operations), (preview.PrepareCommand, preview.PREVIEW_OPERATIONS)):
            items = model.model_json_schema()["properties"]["actions"]["items"]
            self.assertEqual(set(items["discriminator"]["mapping"]), names)

    def test_invalid_selection_never_falls_back_to_full_schema(self):
        for names in (frozenset(), frozenset({"create_task", "unknown"})):
            with self.assertRaises(ValueError):
                preview.preview_tool(None, None, None, operations=names)
