"""Canonical asset categories for the managed Obsidian library."""

import sqlalchemy as sa
from sqlalchemy.sql.elements import ColumnElement

# The first kind in each folder is its default. Explicit subtypes stay in the same folder.
_KINDS_BY_FOLDER = {
    "BinnAgentX/01-Vocabulary": ("vocabulary",),
    "BinnAgentX/02-Grammar": ("grammar",),
    "BinnAgentX/03-Reading": ("reading_skill", "exam_skill"),
    "BinnAgentX/04-Writing": ("writing_expression", "writing_skill"),
}
TARGET_FOLDER_BY_KIND = {
    kind: folder for folder, kinds in _KINDS_BY_FOLDER.items() for kind in kinds
}


def library_asset_kind(source_key: str | None, declared_kind: str) -> str:
    for folder, kinds in _KINDS_BY_FOLDER.items():
        if source_key and source_key.startswith(f"{folder}/"):
            return declared_kind if declared_kind in kinds else kinds[0]
    return declared_kind


def library_asset_kind_sql(
    source_key: ColumnElement[str], declared_kind: ColumnElement[str]
) -> ColumnElement[str]:
    return sa.case(
        *(
            (
                source_key.startswith(f"{folder}/", autoescape=True) & declared_kind.not_in(kinds),
                kinds[0],
            )
            for folder, kinds in _KINDS_BY_FOLDER.items()
        ),
        else_=declared_kind,
    )
