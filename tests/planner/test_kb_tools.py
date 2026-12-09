"""The planner's read-only KB tools: definitions and the dispatcher."""

import json

from claudechestra.planner.kb_tools import KB_TOOL_NAMES, KB_TOOLS, MAX_READ_CHARS, run_kb_tool
from tests.fakes import FakeKnowledgeReader

NOTES = {
    "notes/shopping.md": "# Shopping\n\n#shopping\n- milk\n",
    "notes/book.md": "# Book\n\n#reading Dune\n",
}


def test_two_tools_with_schemas() -> None:
    assert [t["name"] for t in KB_TOOLS] == ["kb_read", "kb_search"]
    assert {"kb_read", "kb_search"} == KB_TOOL_NAMES
    for tool in KB_TOOLS:
        assert tool["input_schema"]["type"] == "object"
        assert "read-only" in tool["description"]


def test_search_returns_json_hits() -> None:
    reader = FakeKnowledgeReader(NOTES)

    content, is_error = run_kb_tool(reader, "kb_search", {"query": "", "tags": ["shopping"]})

    assert not is_error
    assert json.loads(content) == [
        {"path": "notes/shopping.md", "title": "shopping", "tags": ["shopping"]}
    ]
    assert reader.calls == [("search", ("", None, ("shopping",)))]


def test_search_passes_scope_and_query() -> None:
    reader = FakeKnowledgeReader(NOTES)

    content, _ = run_kb_tool(reader, "kb_search", {"query": "dune", "scope": "notes"})

    assert [h["path"] for h in json.loads(content)] == ["notes/book.md"]
    assert reader.calls == [("search", ("dune", "notes", ()))]


def test_search_with_no_hits_says_so() -> None:
    content, is_error = run_kb_tool(FakeKnowledgeReader(NOTES), "kb_search", {"query": "zzz"})
    assert (content, is_error) == ("[]", False)


def test_search_needs_query_or_tags() -> None:
    content, is_error = run_kb_tool(FakeKnowledgeReader(NOTES), "kb_search", {"query": " "})
    assert is_error
    assert "query or tags" in content


def test_read_returns_text() -> None:
    content, is_error = run_kb_tool(
        FakeKnowledgeReader(NOTES), "kb_read", {"path": "notes/book.md"}
    )
    assert (content, is_error) == (NOTES["notes/book.md"], False)


def test_read_truncates_long_notes() -> None:
    reader = FakeKnowledgeReader({"notes/long.md": "x" * (MAX_READ_CHARS + 5)})

    content, is_error = run_kb_tool(reader, "kb_read", {"path": "notes/long.md"})

    assert not is_error
    assert content.startswith("x" * MAX_READ_CHARS + "\n")
    assert f"truncated: the note has {MAX_READ_CHARS + 5} characters" in content


def test_errors_become_error_results() -> None:
    reader = FakeKnowledgeReader(NOTES)

    cases = [
        ("kb_read", {"path": "notes/missing.md"}, "not found: notes/missing.md"),
        ("kb_read", {"path": "../Agent/x.md"}, "outside KB/"),
        ("kb_read", {}, "path"),
        ("kb_search", {"query": "x", "tags": ["a.b"]}, "invalid tag"),
        ("kb_search", {"query": 3}, "query"),
        ("kb_write", {"path": "x"}, "unknown KB tool 'kb_write'"),
    ]
    for name, inputs, needle in cases:
        content, is_error = run_kb_tool(reader, name, inputs)
        assert is_error, name
        assert needle in content, (name, content)
