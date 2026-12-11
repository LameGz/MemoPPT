from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from judgment_store import MEMORY_DELIMITER, MEMORY_END, MEMORY_PREFIX, MEMORY_START, sync_memory_markdown


def test_suggestion_never_creates_or_writes_files(tmp_path):
    ledger = tmp_path / "ledger" / "judgments.jsonl"
    memory = tmp_path / "memory" / "MEMORY.md"
    result = sync_memory_markdown(ledger, memory)
    assert list(tmp_path.iterdir()) == []
    memory.parent.mkdir()
    memory.write_bytes(b"original")
    assert sync_memory_markdown(ledger, memory)["memory_entry"] == result["memory_entry"]
    assert memory.read_bytes() == b"original"
    assert result["memory_entry"].startswith(result["replace_hint"])
    assert not any(token in result["memory_entry"] for token in ("§", "\n", "<!--"))


def test_explicit_write_replaces_one_entry_and_preserves_others(tmp_path):
    memory = tmp_path / "MEMORY.md"
    existing = ["first  ", MEMORY_PREFIX+" old", " last"]
    memory.write_text(MEMORY_DELIMITER.join(existing), encoding="utf-8")
    result = sync_memory_markdown(tmp_path/"judgments.jsonl", memory, write_file=True)
    assert memory.read_text(encoding="utf-8").split(MEMORY_DELIMITER) == [existing[0], result["memory_entry"], existing[2]]


def test_oversize_preserves_original_bytes(tmp_path):
    memory = tmp_path / "MEMORY.md"
    memory.write_bytes(b"a"*2200)
    assert sync_memory_markdown(tmp_path/"ledger", memory, write_file=True)["status"] == "failed"
    assert memory.read_bytes() == b"a"*2200


def test_legacy_block_migrates_to_separate_entry(tmp_path):
    memory = tmp_path / "MEMORY.md"
    memory.write_text(f"earlier note\n\n{MEMORY_START}\nold\n{MEMORY_END}\n", encoding="utf-8")
    result = sync_memory_markdown(tmp_path/"ledger", memory, write_file=True)
    assert memory.read_text(encoding="utf-8") == MEMORY_DELIMITER.join(["earlier note", result["memory_entry"]])
