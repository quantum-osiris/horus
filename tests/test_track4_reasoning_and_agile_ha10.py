from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock

from horus.assimilated import (
    ParsedReasoning,
    ReasoningStreamFilter,
    extract_reasoning_content,
    strip_all_reasoning_blocks,
)
from horus.engine.ollama_chat import OllamaChat


def test_aider_reasoning_code_span_protection_and_extraction() -> None:
    sample = (
        "<think>internal plan</think>\n"
        "Explain `<think>` tags safely:\n"
        "```xml\n<think>keep-in-code</think>\n```\n"
        "<thought>unclosed tail"
    )
    parsed = extract_reasoning_content(sample, preserve_code_spans=True)
    assert isinstance(parsed, ParsedReasoning)
    assert parsed.has_unclosed_reasoning is True
    assert parsed.reasoning_blocks == ("internal plan", "unclosed tail")
    assert "`<think>`" in parsed.answer
    assert "<think>keep-in-code</think>" in parsed.answer

    stripped = strip_all_reasoning_blocks("dangling</think><think/>Visible answer")
    assert stripped == "Visible answer"


def test_ollama_stream_chat_filters_split_reasoning_tags_live() -> None:
    ndjson_lines = [
        json.dumps({"message": {"role": "assistant", "content": "<thi"}}) + "\n",
        json.dumps({"message": {"role": "assistant", "content": "nk>hidden "}}) + "\n",
        json.dumps({"message": {"role": "assistant", "content": "step</thi"}}) + "\n",
        json.dumps({"message": {"role": "assistant", "content": "nk>Clean "}}) + "\n",
        json.dumps({"message": {"role": "assistant", "content": "reply!"}, "done": True}) + "\n",
    ]

    fake_resp = MagicMock()
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = False
    fake_resp.headers = {"content-type": "application/x-ndjson"}
    fake_resp.__iter__.return_value = iter([ln.encode("utf-8") for ln in ndjson_lines])

    client = OllamaChat()
    client._opener = MagicMock()
    client._opener.open.return_value = fake_resp

    emitted: list[str] = []
    assembled, _ = client._stream_chat_with_headers({"model": "test", "messages": []}, emitted.append)
    assert "".join(emitted) == "Clean reply!"
    assert assembled["message"]["content"] == "Clean reply!"
    assert assembled["message"]["thinking"] == "hidden step"


def test_agile_ha10_retargeted_to_horus_android_keyboard() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    roadmap = json.loads((repo_root / "AGILE/Backlog/roadmap.json").read_text(encoding="utf-8"))
    ha10 = next(s for s in roadmap["stories"] if s["id"] == "HA-10")
    assert ha10["repo"] == "horus"
    assert "android/keyboard/" in ha10["scope"]
