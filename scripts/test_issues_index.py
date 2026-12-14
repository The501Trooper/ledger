import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from issues_index import build_index, parse_frontmatter


def write(d: Path, name: str, **meta: str) -> None:
    body = "\n".join(f"{k}: {v}" for k, v in meta.items())
    (d / name).write_text(f"---\n{body}\n---\n\n# body\n", encoding="utf-8")


def test_parse_frontmatter_reads_keys() -> None:
    assert parse_frontmatter('---\nid: BUG-0001\ntitle: "A | B"\n---\nx') == {
        "id": "BUG-0001",
        "title": "A | B",
    }


def test_parse_frontmatter_unterminated_is_empty() -> None:
    assert parse_frontmatter("---\nid: X\n") == {}


def test_index_orders_open_first_then_type_then_priority(tmp_path: Path) -> None:
    write(
        tmp_path,
        "FEAT-0001.md",
        id="FEAT-0001",
        type="feature",
        status="open",
        priority="p2",
        milestone="M2",
        title="Transfers",
    )
    write(
        tmp_path,
        "BUG-0001.md",
        id="BUG-0001",
        type="bug",
        status="open",
        priority="p1",
        milestone="M1",
        title="Crash | on import",
    )
    write(
        tmp_path,
        "TASK-0001.md",
        id="TASK-0001",
        type="task",
        status="done",
        priority="p0",
        milestone="M0",
        title="Foundations",
    )
    (tmp_path / "_TEMPLATE.md").write_text("---\nid: XXX\n---\n", encoding="utf-8")
    out = build_index(tmp_path)
    rows = [line for line in out.splitlines() if line.startswith("| [")]
    assert [r.split("]")[0][3:] for r in rows] == ["BUG-0001", "FEAT-0001", "TASK-0001"]
    assert "Crash \\| on import" in out
    assert "XXX" not in out


def test_index_rejects_missing_id(tmp_path: Path) -> None:
    write(tmp_path, "BUG-0002.md", type="bug", title="no id")
    with pytest.raises(ValueError, match="BUG-0002.md"):
        build_index(tmp_path)
