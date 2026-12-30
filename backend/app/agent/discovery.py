"""Turn-local tool selection from the trusted read and preview registries."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.preview import PREVIEW_OPERATIONS, preview_tool
from app.agent.tools import Tool, ToolIssue

DISCOVER = "discover_tools"
PREPARE = "prepare_command"
_CORE = {"get_tasks", "get_schedule", "ask_clarification"}


def discovery_tools(reads, engine, context, instant):
    active = {name: reads[name] for name in sorted(_CORE)}
    operations = frozenset({"create_task"})
    active[PREPARE] = preview_tool(engine, context, instant, operations=operations)
    catalog = sorted((reads.keys() - _CORE) | (PREVIEW_OPERATIONS - operations))

    class Selection(BaseModel):
        model_config = ConfigDict(extra="forbid")
        names: list[Literal[tuple(catalog)]] = Field(min_length=1, max_length=8)

    def select(args, *, budget):
        nonlocal operations
        requested = frozenset(args.names)
        additions = requested & PREVIEW_OPERATIONS
        if additions:
            if PREPARE not in active:
                raise ToolIssue("error", "preview_blocked_by_retrieval",
                                "Start a new turn to prepare an action after retrieval.")
            operations |= additions
            active[PREPARE] = preview_tool(engine, context, instant, operations=operations)
        active.update({name: reads[name] for name in sorted(requested - additions)})
        return {"available": sorted(requested)}

    active[DISCOVER] = Tool(
        "Call alone to load only needed reads or prepare_command operations for the next round. "
        "After search_knowledge only reads are available.", Selection, select,
    )
    return active
