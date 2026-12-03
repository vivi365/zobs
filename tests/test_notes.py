from __future__ import annotations

from pathlib import Path

import pytest

from zobs import notes
from zobs.notes import FrontmatterNotes, Note, NoteSourceError


def test_parse_frontmatter() -> None:
    text = "---\nfoo: bar\nnum: 3\n---\nBody\n"
    assert notes.parse_frontmatter(text) == {"foo": "bar", "num": 3}
    assert notes.parse_frontmatter("No frontmatter") == {}


def test_frontmatter_indexes_only_opted_in(tmp_path: Path) -> None:
    note = "---\ncitekey: Foo2020\nzotero_key: AB12CD34\n---\n"
    (tmp_path / "in.md").write_text(note)
    (tmp_path / "out.md").write_text("---\ncitekey: Bar2021\n---\n")
    (tmp_path / "list.md").write_text("---\n- just\n- a list\n---\n")

    index = FrontmatterNotes("obsidian", tmp_path).index()

    assert index == {"AB12CD34": Note(tmp_path / "in.md", "Foo2020")}


def test_frontmatter_missing_root_raises(tmp_path: Path) -> None:
    with pytest.raises(NoteSourceError, match="vault notes not accessible"):
        FrontmatterNotes("vault", tmp_path / "missing").index()


def test_parse_sources_obsidian_shorthand_and_extra_sources(tmp_path: Path) -> None:
    sources = notes.parse_sources(f"foam={tmp_path}/foam", f"{tmp_path}/vault")
    assert [s.name for s in sources] == ["obsidian", "foam"]
    assert all(isinstance(s, FrontmatterNotes) for s in sources)
    assert sources[0].root == tmp_path / "vault"


def test_parse_sources_expands_home() -> None:
    (source,) = notes.parse_sources("n=~/papers")
    assert source.root == Path.home() / "papers"


@pytest.mark.parametrize(
    "spec",
    ["just-a-path", "=~/x", "zotero=~/x", "bad name=~/x", "a=~/x;a=~/y"],
)
def test_parse_sources_rejects_bad_entries(spec: str) -> None:
    with pytest.raises(NoteSourceError):
        notes.parse_sources(spec)


def test_obsidian_twice_is_rejected() -> None:
    with pytest.raises(NoteSourceError, match="configured twice"):
        notes.parse_sources("obsidian=~/b", "~/a")


class _Static:
    def __init__(self, name: str, location: str) -> None:
        self.name = name
        self.location = location

    def index(self) -> dict[str, Note]:
        return {"AB12CD34": Note(Path(self.location) / "x.md", "FromPlugin")}


def test_plugin_kind_is_used_and_windows_paths_are_not_kinds() -> None:
    kinds = {**notes.BUILTIN, "static": _Static}
    plug, plain = notes.parse_sources("p=static:/somewhere;w=C:/notes", kinds=kinds)
    assert isinstance(plug, _Static) and plug.location == "/somewhere"
    assert isinstance(plain, FrontmatterNotes)  # "C" is not a registered kind


def test_plugin_must_return_a_note_source() -> None:
    kinds = {**notes.BUILTIN, "broken": lambda name, loc: object()}
    with pytest.raises(NoteSourceError, match="did not return a NoteSource"):
        notes.parse_sources("b=broken:x", kinds=kinds)


def test_index_all_first_source_wins(capsys) -> None:
    a, b = _Static("a", "/one"), _Static("b", "/two")
    merged = notes.index_all([a, b])
    assert merged["AB12CD34"].source == "a"
    assert "ignored" in capsys.readouterr().out
