"""Small Markdown front matter helpers."""

from __future__ import annotations

import re
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Mapping


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def markdown_body_stats(md_text: str) -> dict[str, int]:
    body = md_text
    if body.startswith("---\n"):
        parts = body.split("\n---", 1)
        if len(parts) == 2:
            body = parts[1].lstrip("\n")
    words = re.findall(r"\w+", body, flags=re.UNICODE)
    return {
        "body_chars": len(body.strip()),
        "word_count": len(words),
    }


def _format_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)

    text = str(value)
    if text == "":
        return '""'

    plain_pattern = re.compile(r"^[A-Za-z0-9_@./:+%?&=#, -]+$")
    needs_quotes = (
        text != text.strip()
        or "\n" in text
        or '"' in text
        or "\\" in text
        or bool(re.search(r":\s|\s#", text))
        or text.startswith(("-", "{", "}", "[", "]", "&", "*", "!", "|", ">", "%", "@", "`"))
        or text.lower() in {"true", "false", "null", "yes", "no", "on", "off"}
        or not plain_pattern.match(text)
    )
    if not needs_quotes:
        return text

    escaped = (
        text.replace("\\", "\\\\")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace('"', '\\"')
    )
    return f'"{escaped}"'


def front_matter_block(meta: Mapping[str, object]) -> str:
    lines = ["---"]
    for key, value in meta.items():
        if value is None:
            continue
        lines.append(f"{key}: {_format_value(value)}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def build_instapaper_front_matter(
    *,
    title: str,
    instapaper_id: str,
    source_name: str,
    html_generated_at: str,
    markdown_body: str,
    ingested_at: str | None = None,
) -> str:
    meta: OrderedDict[str, object] = OrderedDict()
    meta["source"] = "instapaper"
    if title:
        meta["title"] = title
    if instapaper_id:
        meta["instapaper_id"] = instapaper_id
    if source_name:
        meta["source_name"] = source_name
    meta["instapaper_html_generated_at"] = html_generated_at or utc_now_iso()
    meta["ingested_at"] = ingested_at or utc_now_iso()
    meta.update(markdown_body_stats(markdown_body))
    return front_matter_block(meta)
