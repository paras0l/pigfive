"""Invocation-scoped Learning Skill context shared by tools and model adapters."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ActiveLearningSkill(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    skill_id: str
    version: str
    family_id: str | None = None
    variant_id: str | None = None
    instructions_markdown: str = Field(min_length=1)
    allowed_tools: frozenset[str] = Field(default_factory=frozenset)

    @model_validator(mode="after")
    def validate_variant_identity(self) -> ActiveLearningSkill:
        if (self.family_id is None) != (self.variant_id is None):
            raise ValueError("active_learning_skill_variant_identity_incomplete")
        if self.family_id is not None and self.skill_id != f"{self.family_id}.{self.variant_id}":
            raise ValueError("active_learning_skill_variant_identity_mismatch")
        return self

    def prompt_block(self) -> str:
        tools = ", ".join(sorted(self.allowed_tools)) or "none"
        variant_attributes = (
            f' family="{self.family_id}" variant="{self.variant_id}"'
            if self.family_id is not None and self.variant_id is not None
            else ""
        )
        return (
            f'<learning_skill id="{self.skill_id}" version="{self.version}"'
            f"{variant_attributes}>\n"
            f"{self.instructions_markdown}\n允许工具: {tools}\n"
            "</learning_skill>"
        )


_active_skill: ContextVar[ActiveLearningSkill | None] = ContextVar(
    "binnagent_active_learning_skill", default=None
)


def current_learning_skill() -> ActiveLearningSkill | None:
    return _active_skill.get()


@contextmanager
def learning_skill_scope(skill: ActiveLearningSkill | None) -> Iterator[None]:
    token = _active_skill.set(skill)
    try:
        yield
    finally:
        _active_skill.reset(token)


__all__ = ["ActiveLearningSkill", "current_learning_skill", "learning_skill_scope"]
