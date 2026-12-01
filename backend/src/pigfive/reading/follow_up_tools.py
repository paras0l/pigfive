"""Bind read-only learning tools to an authorized intensive reading follow-up."""

import json
from hashlib import sha256

from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.tools import ToolContext, ToolResult, ToolStatus, runtime_registry
from pigfive.agent.tools.contracts import ModelTool, ToolPayload
from pigfive.agent.tools.registry import DICTIONARY_LOOKUP_TOOL
from pigfive.agent.tools.tool_audit import SqlAlchemyToolAuditPort
from pigfive.agent.tools.tool_policy import SqlAlchemyToolPolicyPort
from pigfive.agent.tools.tool_usage import SqlAlchemyToolUsagePort
from pigfive.reading.route_runtime import tool_executor
from pigfive.reading.word_analysis import analyze_word


async def follow_up_tools(
    connection: AsyncConnection, context: ToolContext, selected_text: str
) -> tuple[ModelTool, ...]:
    skill = context.learning_skill
    policy = SqlAlchemyToolPolicyPort(connection)
    if (
        skill is None
        or DICTIONARY_LOOKUP_TOOL not in skill.allowed_tools
        or not await policy.is_enabled(tool_name=DICTIONARY_LOOKUP_TOOL)
    ):
        return ()

    async def lookup(arguments: ToolPayload) -> ToolResult[ToolPayload]:
        async def run(_: ToolContext) -> ToolResult[ToolPayload]:
            word = analyze_word(arguments["word"], selected_text, require_in_context=True)
            if word is None:
                return ToolResult(
                    status=ToolStatus.REJECTED, reason_codes=["dictionary_word_outside_selection"]
                )
            data: ToolPayload = {"word": word.word, "found": word.entry is not None}
            if word.entry is not None:
                data.update(
                    headword=word.entry.headword,
                    dictionary_ref=word.entry.provider_ref,
                    note=word.entry.note,
                )
            if word.sense is not None:
                data["contextual_sense"] = word.sense.explanation
            return ToolResult(status=ToolStatus.SUCCEEDED, data=data)

        argument_identity = json.dumps(arguments, sort_keys=True)
        invocation_key = sha256(
            f"{context.invocation_key}:{DICTIONARY_LOOKUP_TOOL}:{argument_identity}".encode()
        ).hexdigest()
        return await tool_executor.execute(
            DICTIONARY_LOOKUP_TOOL,
            context.model_copy(update={"invocation_key": invocation_key}),
            run,
            payload=arguments,
            usage_port=SqlAlchemyToolUsagePort(connection),
            audit_port=SqlAlchemyToolAuditPort(connection),
            policy_port=policy,
        )

    return (
        ModelTool(
            name="lookup_dictionary",
            description="查询原句中一个英文单词的考研词典义项和搭配。",
            parameters=runtime_registry.get(DICTIONARY_LOOKUP_TOOL).input_schema,
            invoke=lookup,
        ),
    )
