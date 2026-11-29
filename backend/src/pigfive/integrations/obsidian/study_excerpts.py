"""Read study content with exact offsets into the shared Markdown payload."""

import re

_HIDDEN_COMMENT = re.compile(r"<!--.*?-->|%%.*?%%", re.DOTALL)
_EXCERPT_PREFIX = re.compile(r"^\s*(?:(?:>\s*|(?:[-*+]|\d+[.)]|\[[ xX]\])\s+))*")
_HEADING = re.compile(r"^#{1,6}(?:\s|$)")
_STRUCTURE = re.compile(r"^(?:\[![^\]\s]+\]|`{3,}|~{3,}|<!--|%%|\[[^\]]+\]:\s)")
_LINK_OR_PLACEHOLDER = re.compile(
    r"!?\[\[[^\]]+\]\]|!?\[[^\]]*\]\([^)]*\)|<?[a-z]+://[^\s>]+>?|{{[^}]+}}",
    re.IGNORECASE,
)
_FLASHCARD_TEMPLATE_PROMPTS = {
    "先说出核心含义，再回忆一个搭配或例句。",  # noqa: RUF001
    "先填写“核心含义”。下面两张卡会复用同一份内容，不需要重复维护释义。",  # noqa: RUF001
    "先填写“核心含义”。下面的卡片会复用这份内容，不需要重复维护释义。",  # noqa: RUF001
}


def study_excerpt(line: str, heading: str) -> tuple[int, str] | None:
    """Return the visible source span when the line has study content."""
    body = _EXCERPT_PREFIX.sub("", line, count=1)
    start = len(line) - len(body)
    text = body.rstrip()
    if _HEADING.match(text) or _STRUCTURE.match(text):
        return None
    if heading == "闪卡" and (
        text in _FLASHCARD_TEMPLATE_PROMPTS or ("::" in text and "![[#" in text)
    ):
        return None
    if not re.search(r"[^\W_]", _LINK_OR_PLACEHOLDER.sub("", text)):
        return None
    return start, text


def study_blocks(text: str) -> list[tuple[int, str, str]]:
    """Exact source offsets in the authorized payload, including after ignored Markdown."""
    masked = _HIDDEN_COMMENT.sub(lambda m: re.sub(r"[^\r\n]", "\x00", m[0]), text)
    result = []
    heading = ""
    in_frontmatter = masked.startswith("---\n") or masked.startswith("---\r\n")
    fence = ""
    offset = 0
    for line in masked.splitlines(keepends=True):
        start = offset
        offset += len(line)
        value = line.strip()
        if in_frontmatter:
            if start and value == "---":
                in_frontmatter = False
            continue
        if (fence_marker := re.match(r"^(`{3,}|~{3,})(.*)$", value)) is not None:
            delimiter, trailing = fence_marker.groups()
            if not fence:
                fence = delimiter
            elif not trailing.strip() and delimiter.startswith(fence):
                fence = ""
            continue
        if fence or not value:
            continue
        if _HEADING.match(value):
            heading = value.lstrip("# ").strip()[:180]
            continue
        for segment in re.finditer(r"[^\x00\r\n]+", line):
            if (excerpt := study_excerpt(segment[0], heading)) is None:
                continue
            lead, content = excerpt
            for part in re.finditer(r"\S(?:.{0,698}\S)?(?=\s|$)|\S{1,700}", content):
                quote = part[0]
                result.append((start + segment.start() + lead + part.start(), heading, quote))
    return result
