from __future__ import annotations

from pathlib import Path

import pytest

import zobs.sync as sync


def test_slugify_basic() -> None:
    assert sync.slugify("A Study: on / test?") == "A_Study_on__test"
    assert len(sync.slugify("a" * 200)) == 80


def test_year_from_date() -> None:
    assert sync.year_from_date("2025") == "2025"
    assert sync.year_from_date("2025-06-19") == "2025"
    assert sync.year_from_date("2026-07-15T00:22:32Z") == "2026"
    assert sync.year_from_date("June 2025") == "2025"  # was "June" under date[:4]
    assert sync.year_from_date("May 5, 2024") == "2024"
    assert sync.year_from_date("") == ""
    assert sync.year_from_date(None) == ""
    assert sync.year_from_date("forthcoming") == ""


def test_build_bib_entry_parses_year_from_messy_date() -> None:
    item = {
        "data": {
            "itemType": "conferencePaper",
            "title": "T",
            "date": "April 2026",
            "creators": [],
            "proceedingsTitle": "Proc.",
        }
    }
    assert "year      = {2026}," in sync.build_bib_entry(item, "key2026")


def test_load_config_rejects_blank_required(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_API_KEY", "abc")
    monkeypatch.setenv("ZOTERO_COLLECTION", "   ")

    with pytest.raises(SystemExit):
        sync.load_config()

    out = capsys.readouterr().out
    assert "Missing required .env variables" in out


def test_citation_key_from_item_prefers_bbt_then_extra_then_fallback() -> None:
    data = {"citationKey": "ZeroRootCauseAnalyses"}
    assert sync.citation_key_from_item(data, "AB12CD34") == "ZeroRootCauseAnalyses"

    data = {"extra": "Citation Key: FromExtra\nOther: Value"}
    assert sync.citation_key_from_item(data, "AB12CD34") == "FromExtra"

    data = {"extra": "Other: Value"}
    assert sync.citation_key_from_item(data, "AB12CD34") == "AB12CD34"


def test_main_sync_with_obsidian_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeZotero:
        def __init__(self, *args, **kwargs):
            pass

        def collections(self):
            return [{"data": {"name": "Papers", "key": "COLL0001"}}]

        def collection_items(self, collection_key, itemType=None):
            assert collection_key == "COLL0001"
            return [
                {
                    "data": {
                        "title": "Great Paper",
                        "key": "AB12CD34",
                        "itemType": "journalArticle",
                        "creators": [
                            {
                                "creatorType": "author",
                                "firstName": "Ada",
                                "lastName": "Lovelace",
                            }
                        ],
                        "date": "2020-01-01",
                        "publicationTitle": "Journal",
                        "DOI": "10.1000/test",
                    }
                },
                {
                    "data": {
                        "key": "ATTACH01",
                        "itemType": "attachment",
                        "parentItem": "AB12CD34",
                        "contentType": "application/pdf",
                    }
                },
            ]

        def everything(self, result):
            return result

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sync.zotero, "Zotero", FakeZotero)

    storage = tmp_path / "Zotero" / "storage" / "ATTACH01"
    storage.mkdir(parents=True)
    (storage / "paper.pdf").write_text("pdf")

    notes_root = tmp_path / "obsidian"
    notes_root.mkdir()
    note = notes_root / "great.md"
    note.write_text("---\ncitekey: Lovelace2020\nzotero_key: AB12CD34\n---\n")

    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_API_KEY", "abc")
    monkeypatch.setenv("ZOTERO_COLLECTION", "Papers")
    monkeypatch.setenv("ZOTERO_STORAGE", str(tmp_path / "Zotero" / "storage"))
    monkeypatch.setenv("OBSIDIAN_NOTES", str(notes_root))

    sync.main()

    papers_dir = tmp_path / "references" / "papers"
    notes_dir = tmp_path / "references" / "notes"
    bib = tmp_path / "references" / "refs.bib"

    linked = list(papers_dir.iterdir())
    assert len(linked) == 1
    assert linked[0].name.startswith("Lovelace2020_")
    assert linked[0].is_symlink()

    note_link = notes_dir / "obsidian" / "Lovelace2020.md"
    assert note_link.is_symlink()

    bib_text = bib.read_text()
    assert "@article{Lovelace2020" in bib_text
    assert "Great Paper" in bib_text


def _fake_zotero(item_key: str, title: str, attach_key: str):
    """Build a minimal FakeZotero class for a single-item collection."""

    class Fake:
        def __init__(self, *a, **kw):
            pass

        def collections(self):
            return []

        def collection_items(self, coll, itemType=None):
            return [
                {
                    "data": {
                        "title": title,
                        "key": item_key,
                        "itemType": "journalArticle",
                        "creators": [],
                        "date": "2020",
                        "publicationTitle": "",
                        "DOI": "",
                    }
                },
                {
                    "data": {
                        "key": attach_key,
                        "itemType": "attachment",
                        "parentItem": item_key,
                        "contentType": "application/pdf",
                    }
                },
            ]

        def everything(self, result):
            return result

    return Fake


def test_cleanup_removes_stale_symlinks_on_collection_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching collection removes old PDFs and Obsidian note symlinks."""
    storage = tmp_path / "Zotero" / "storage"
    for key, fname in [("ATCHA001", "a.pdf"), ("ATCHB001", "b.pdf")]:
        (storage / key).mkdir(parents=True)
        (storage / key / fname).write_text("pdf")

    notes_root = tmp_path / "obsidian"
    notes_root.mkdir()
    (notes_root / "note_a.md").write_text(
        "---\ncitekey: AuthorA2020\nzotero_key: AAAAAAAA\n---\n"
    )
    (notes_root / "note_b.md").write_text(
        "---\ncitekey: AuthorB2021\nzotero_key: BBBBBBBB\n---\n"
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_API_KEY", "abc")
    monkeypatch.setenv("ZOTERO_STORAGE", str(storage))
    monkeypatch.setenv("OBSIDIAN_NOTES", str(notes_root))

    papers_dir = tmp_path / "references" / "papers"
    obsidian_dir = tmp_path / "references" / "notes" / "obsidian"

    # Run 1: collection A
    monkeypatch.setenv("ZOTERO_COLLECTION", "AAAAAAAA")
    monkeypatch.setattr(
        sync.zotero, "Zotero", _fake_zotero("AAAAAAAA", "Paper A", "ATCHA001")
    )
    sync.main()

    assert any(p.name.startswith("AuthorA2020_") for p in papers_dir.iterdir())
    assert (obsidian_dir / "AuthorA2020.md").is_symlink()

    # Run 2: collection B — A's artefacts should be gone
    monkeypatch.setenv("ZOTERO_COLLECTION", "BBBBBBBB")
    monkeypatch.setattr(
        sync.zotero, "Zotero", _fake_zotero("BBBBBBBB", "Paper B", "ATCHB001")
    )
    sync.main()

    pdf_names = [p.name for p in papers_dir.iterdir()]
    assert not any(
        n.startswith("AuthorA2020_") for n in pdf_names
    ), "stale PDF not removed"
    assert any(n.startswith("AuthorB2021_") for n in pdf_names), "new PDF not linked"
    assert not (
        obsidian_dir / "AuthorA2020.md"
    ).exists(), "stale note symlink not removed"
    assert (obsidian_dir / "AuthorB2021.md").is_symlink(), "new note not linked"


def test_cleanup_removes_broken_symlink_when_obsidian_note_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting an Obsidian note removes its dangling symlink on the next run."""
    storage = tmp_path / "Zotero" / "storage" / "ATCHA001"
    storage.mkdir(parents=True)
    (storage / "a.pdf").write_text("pdf")

    notes_root = tmp_path / "obsidian"
    notes_root.mkdir()
    note = notes_root / "note_a.md"
    note.write_text("---\ncitekey: AuthorA2020\nzotero_key: AAAAAAAA\n---\n")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_API_KEY", "abc")
    monkeypatch.setenv("ZOTERO_COLLECTION", "AAAAAAAA")
    monkeypatch.setenv("ZOTERO_STORAGE", str(tmp_path / "Zotero" / "storage"))
    monkeypatch.setenv("OBSIDIAN_NOTES", str(notes_root))
    monkeypatch.setattr(
        sync.zotero, "Zotero", _fake_zotero("AAAAAAAA", "Paper A", "ATCHA001")
    )

    sync.main()

    obsidian_dir = tmp_path / "references" / "notes" / "obsidian"
    assert (obsidian_dir / "AuthorA2020.md").is_symlink()

    # Delete the source note — symlink becomes dangling
    note.unlink()
    assert not (obsidian_dir / "AuthorA2020.md").exists()  # confirm it's broken

    sync.main()

    assert not (
        obsidian_dir / "AuthorA2020.md"
    ).exists(), "broken symlink not cleaned up"
    assert not (
        obsidian_dir / "AuthorA2020.md"
    ).is_symlink(), "dangling symlink still present"


def test_main_sync_fallback_to_zotero_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeZotero:
        def __init__(self, *args, **kwargs):
            pass

        def collections(self):
            return [{"data": {"name": "Papers", "key": "COLL0002"}}]

        def collection_items(self, collection_key, itemType=None):
            assert collection_key == "COLL0002"
            return [
                {
                    "data": {
                        "title": "Fallback Note Paper",
                        "key": "ZZ99YY88",
                        "itemType": "journalArticle",
                        "creators": [],
                        "date": "2019",
                        "publicationTitle": "",
                        "DOI": "",
                    }
                },
                {
                    "data": {
                        "key": "ATTACH02",
                        "itemType": "attachment",
                        "parentItem": "ZZ99YY88",
                        "contentType": "application/pdf",
                    }
                },
                {
                    "data": {
                        "key": "NOTE0002",
                        "itemType": "note",
                        "parentItem": "ZZ99YY88",
                        "note": "<p>Hi<br/>there</p>",
                    }
                },
            ]

        def everything(self, result):
            return result

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sync.zotero, "Zotero", FakeZotero)

    storage = tmp_path / "Zotero" / "storage" / "ATTACH02"
    storage.mkdir(parents=True)
    (storage / "paper.pdf").write_text("pdf")

    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_API_KEY", "abc")
    monkeypatch.setenv("ZOTERO_COLLECTION", "Papers")
    monkeypatch.setenv("ZOTERO_STORAGE", str(tmp_path / "Zotero" / "storage"))
    monkeypatch.delenv("OBSIDIAN_NOTES", raising=False)

    sync.main()

    notes_dir = tmp_path / "references" / "notes"
    note_file = notes_dir / "zotero" / "ZZ99YY88.md"
    assert note_file.exists()
    text = note_file.read_text()
    assert "Imported from Zotero" in text
    assert "Hi\nthere" in text


# ── library type (user vs group) ────────────────────────────────────────────


def _recording_zotero(calls: list) -> type:
    """A Zotero stub over an empty collection that records constructor args."""

    class Fake:
        def __init__(self, *args, **kwargs):
            calls.append(args)

        def collections(self):
            return [{"data": {"name": "Papers", "key": "COLL0001"}}]

        def collection_items(self, collection_key, itemType=None):
            return []

        def everything(self, result):
            return result

    return Fake


def _library_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Everything a run needs except the library type and its ID."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZOTERO_API_KEY", "abc")
    monkeypatch.setenv("ZOTERO_COLLECTION", "Papers")
    monkeypatch.setenv("ZOTERO_STORAGE", str(tmp_path / "storage"))
    for var in (
        "OBSIDIAN_NOTES",
        "ZOTERO_BBT_URL",
        "ZOTERO_LIBRARY_TYPE",
        "ZOTERO_GROUP_ID",
        "ZOTERO_USER_ID",
    ):
        monkeypatch.delenv(var, raising=False)


def test_load_config_defaults_to_the_user_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ZOTERO_USER_ID", "123")

    cfg = sync.load_config()

    assert cfg["library_id"] == "123"
    assert cfg["library_type"] == "user"


def test_load_config_treats_commented_library_type_as_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_LIBRARY_TYPE", "# group")

    assert sync.load_config()["library_type"] == "user"


def test_load_config_group_mode_uses_the_group_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ZOTERO_LIBRARY_TYPE", "group")
    monkeypatch.setenv("ZOTERO_GROUP_ID", "987654")

    cfg = sync.load_config()

    assert cfg["library_id"] == "987654"
    assert cfg["library_type"] == "group"


def test_load_config_group_mode_asks_for_group_id_not_user_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _library_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ZOTERO_LIBRARY_TYPE", "group")
    monkeypatch.setenv("ZOTERO_USER_ID", "123")

    with pytest.raises(SystemExit):
        sync.load_config()

    out = capsys.readouterr().out
    assert "Missing required .env variables: ZOTERO_GROUP_ID" in out
    assert "ZOTERO_USER_ID" not in out


def test_load_config_rejects_invalid_library_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _library_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_LIBRARY_TYPE", "team")

    with pytest.raises(SystemExit):
        sync.load_config()

    out = capsys.readouterr().out
    assert "Invalid ZOTERO_LIBRARY_TYPE 'team'. Expected 'user' or 'group'." in out
    assert "Copy .env.example to .env" in out


def test_main_builds_a_user_client_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list = []
    _library_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setattr(sync.zotero, "Zotero", _recording_zotero(calls))

    sync.main()

    assert calls == [("123", "user", "abc")]


def test_main_builds_a_group_client_without_a_user_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list = []
    _library_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ZOTERO_LIBRARY_TYPE", "group")
    monkeypatch.setenv("ZOTERO_GROUP_ID", "987654")
    monkeypatch.setattr(sync.zotero, "Zotero", _recording_zotero(calls))

    sync.main()

    assert calls == [("987654", "group", "abc")]


def test_main_sync_with_extra_note_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-Obsidian ZOBS_NOTES source links into its own folder."""
    storage = tmp_path / "Zotero" / "storage" / "ATCHA001"
    storage.mkdir(parents=True)
    (storage / "a.pdf").write_text("pdf")

    foam = tmp_path / "foam"
    foam.mkdir()
    (foam / "a.md").write_text("---\ncitekey: AuthorA2020\nzotero_key: AAAAAAAA\n---\n")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_API_KEY", "abc")
    monkeypatch.setenv("ZOTERO_COLLECTION", "AAAAAAAA")
    monkeypatch.setenv("ZOTERO_STORAGE", str(tmp_path / "Zotero" / "storage"))
    monkeypatch.delenv("OBSIDIAN_NOTES", raising=False)
    monkeypatch.setenv("ZOBS_NOTES", f"foam={foam}")
    monkeypatch.setattr(
        sync.zotero, "Zotero", _fake_zotero("AAAAAAAA", "Paper A", "ATCHA001")
    )

    sync.main()

    notes_dir = tmp_path / "references" / "notes"
    assert (notes_dir / "foam" / "AuthorA2020.md").is_symlink()
    assert not (notes_dir / "obsidian").exists()
    assert "@article{AuthorA2020" in (tmp_path / "references" / "refs.bib").read_text()


def test_missing_notes_folder_aborts_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZOTERO_USER_ID", "123")
    monkeypatch.setenv("ZOTERO_API_KEY", "abc")
    monkeypatch.setenv("ZOTERO_COLLECTION", "AAAAAAAA")
    monkeypatch.setenv("OBSIDIAN_NOTES", str(tmp_path / "nope"))
    monkeypatch.delenv("ZOBS_NOTES", raising=False)

    with pytest.raises(SystemExit):
        sync.main()
    assert "obsidian notes not accessible" in capsys.readouterr().out
