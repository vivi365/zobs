from __future__ import annotations

import argparse

from zobs import augment
from zobs.metadata import Metadata, Resolution
from zobs.sync import build_bib_entry


def _args(**over):
    base = dict(
        select=None,
        all=False,
        include_complete=False,
        as_json=False,
        dry_run=False,
        yes=False,
        no_zotero=False,
        no_bib=False,
        overwrite=False,
        no_repair=False,
        no_fix_authors=False,
        min_confidence=93.0,
        sources="crossref",
        refresh=False,
    )
    base.update(over)
    return argparse.Namespace(**base)


# ── completeness model ──────────────────────────────────────────────────────


def test_missing_fields_by_type() -> None:
    journal = {"itemType": "journalArticle", "title": "T", "date": "2020"}
    assert set(augment.missing_fields(journal)) == {"creators", "venue", "pages"}

    conf = {
        "itemType": "conferencePaper",
        "title": "T",
        "date": "2020",
        "pages": "1-9",
        "proceedingsTitle": "Proc",
        "creators": [{"creatorType": "author", "lastName": "X"}],
    }
    assert augment.missing_fields(conf) == []


def test_malformed_detects_bad_year_and_pages() -> None:
    assert augment.malformed_fields({"date": "June"}) == ["date"]
    assert augment.malformed_fields({"date": "2020", "pages": "n. pag."}) == ["pages"]
    assert augment.malformed_fields({"date": "2020-06", "pages": "10-20"}) == []


def test_malformed_detects_et_al_creator() -> None:
    def creators(*names):
        return {
            "date": "2020",
            "creators": [{"creatorType": "author", "lastName": n} for n in names],
        }

    assert augment.malformed_fields(creators("Xiao", "et al.")) == ["creators"]
    assert augment.malformed_fields(creators("Xiao", "et al")) == ["creators"]
    assert augment.malformed_fields(creators("Xiao")) == []
    # a real surname that merely starts with "et al" letters is not truncation
    assert augment.malformed_fields(creators("Etal")) == []
    # editors are not authors
    data = {
        "date": "2020",
        "creators": [{"creatorType": "editor", "lastName": "et al."}],
    }
    assert augment.malformed_fields(data) == []


def test_preprint_with_arxiv_id_is_complete() -> None:
    data = {
        "itemType": "preprint",
        "title": "T",
        "date": "2026",
        "archiveID": "arXiv:2607.12316",
        "creators": [{"creatorType": "author", "lastName": "X"}],
    }
    assert augment.missing_fields(data) == []


# ── plan_changes ────────────────────────────────────────────────────────────


def _plan(data, meta, tier="exact", **over):
    cand = augment.Candidate(
        key="K",
        citekey="ck",
        item_type=data["itemType"],
        title=data.get("title", ""),
        doi=str(data.get("DOI") or ""),
        missing=augment.missing_fields(data),
        malformed=augment.malformed_fields(data),
        item={"key": "K", "version": 1, "data": data},
    )
    return augment.plan_changes(cand, Resolution(meta, tier), _args(**over))


def test_plan_fills_blanks_only() -> None:
    data = {
        "itemType": "journalArticle",
        "title": "T",
        "date": "",
        "publicationTitle": "Existing Journal",
        "creators": [{"creatorType": "author", "lastName": "X"}],
    }
    meta = Metadata(
        container_title="Canonical Journal", volume="4", pages="1-9", year=2021
    )
    plan = _plan(data, meta)
    assert plan.changes["volume"] == ("", "4")  # filled even though not "required"
    assert plan.changes["date"] == ("", "2021")
    assert "publicationTitle" not in plan.changes  # already had a value


def test_plan_overwrite_replaces_on_exact() -> None:
    data = {
        "itemType": "journalArticle",
        "title": "T",
        "date": "2021",
        "publicationTitle": "Old",
        "creators": [{"creatorType": "author", "lastName": "X"}],
    }
    meta = Metadata(container_title="New", year=2021)
    plan = _plan(data, meta, overwrite=True)
    assert plan.changes["publicationTitle"] == ("Old", "New")


def test_plan_repairs_malformed_year() -> None:
    data = {
        "itemType": "conferencePaper",
        "title": "T",
        "date": "June",
        "proceedingsTitle": "P",
        "pages": "1-9",
        "creators": [{"creatorType": "author", "lastName": "X"}],
    }
    plan = _plan(data, Metadata(year=2025, month=6))
    assert plan.changes["date"] == ("June", "2025-06")

    plan_norepair = _plan(data, Metadata(year=2025, month=6), no_repair=True)
    assert "date" not in plan_norepair.changes


def test_plan_none_metadata_no_changes() -> None:
    data = {"itemType": "journalArticle", "title": "T", "date": ""}
    plan = _plan(data, None)
    assert plan.changes == {}
    assert plan.still_missing  # unchanged, still incomplete


# ── author repair ───────────────────────────────────────────────────────────

_NINE = [
    ("Yang", "Xiao"),
    ("Bihuan", "Chen"),
    ("Chendong", "Yu"),
    ("Zhengzi", "Xu"),
    ("Zimu", "Yuan"),
    ("Feng", "Li"),
    ("Binghong", "Liu"),
    ("Yang", "Liu"),
    ("Wei", "Huo"),
]


def _journal(creators, **over):
    data = {
        "itemType": "journalArticle",
        "title": "MVP: Detecting Vulnerabilities using Patch-Enhanced Signatures",
        "date": "2020",
        "publicationTitle": "USENIX Security",
        "pages": "1165-1182",
        "creators": creators,
    }
    data.update(over)
    return data


def _author(last, first="", ctype="author"):
    return {"creatorType": ctype, "firstName": first, "lastName": last}


def test_truncated_author_list_is_extended() -> None:
    data = _journal([_author("Xiao", "Yang")])
    plan = _plan(data, Metadata(authors=_NINE))
    old, new = plan.changes["creators"]
    assert len(old) == 1
    assert [c["lastName"] for c in new] == [f for _, f in _NINE]
    assert new[0] == {"creatorType": "author", "firstName": "Yang", "lastName": "Xiao"}


def test_low_tier_never_rewrites_authors() -> None:
    data = _journal([_author("Xiao", "Yang")])
    plan = _plan(data, Metadata(authors=_NINE), tier="low")
    assert "creators" not in plan.changes


def test_non_superset_authors_rejected() -> None:
    # the resolved list is longer but drops a surname we already hold, so it
    # is a different paper's author list
    data = _journal([_author("Xiao", "Yang"), _author("Nobody", "A")])
    plan = _plan(data, Metadata(authors=_NINE))
    assert "creators" not in plan.changes


def test_first_author_mismatch_rejected() -> None:
    data = _journal([_author("Huo", "Wei")])
    plan = _plan(data, Metadata(authors=_NINE))
    assert "creators" not in plan.changes


def test_shorter_or_equal_author_list_left_alone() -> None:
    data = _journal([_author(f, g) for g, f in _NINE])
    plan = _plan(data, Metadata(authors=_NINE[:3]))
    assert "creators" not in plan.changes


def test_editors_are_preserved_around_the_author_block() -> None:
    data = _journal([_author("Xiao", "Yang"), _author("Ed", "E", ctype="editor")])
    plan = _plan(data, Metadata(authors=_NINE))
    _, new = plan.changes["creators"]
    assert new[-1] == {"creatorType": "editor", "firstName": "E", "lastName": "Ed"}
    assert [c["creatorType"] for c in new[:-1]] == ["author"] * 9


def test_no_fix_authors_opts_out() -> None:
    data = _journal([_author("Xiao", "Yang")])
    plan = _plan(data, Metadata(authors=_NINE), no_fix_authors=True)
    assert "creators" not in plan.changes


def test_single_name_blob_is_brace_wrapped_in_bib() -> None:
    data = _journal([_author("Xiao", "Yang")])
    meta = Metadata(authors=[("Yang", "Xiao"), ("", "CERN")])
    plan = _plan(data, meta)
    entry = build_bib_entry(plan.applied_item, "ck")
    assert "author  = {Xiao, Yang and {CERN}}" in entry


def test_applied_item_carries_the_new_authors_into_the_bib() -> None:
    data = _journal([_author("Xiao", "Yang")])
    plan = _plan(data, Metadata(authors=_NINE))
    entry = build_bib_entry(plan.applied_item, "mvp")
    assert "Xiao, Yang and Chen, Bihuan" in entry
    assert "Huo, Wei}" in entry
    assert plan.still_missing == []


def test_creators_rendered_readably_in_the_diff(capsys) -> None:
    data = _journal([_author("Xiao", "Yang")])
    plan = _plan(data, Metadata(authors=_NINE))
    augment.show_plans([plan])
    out = capsys.readouterr().out
    assert "Xiao (1 author)  ->  Xiao, Chen, Yu +6 (9 authors)" in out


# ── bib splice ──────────────────────────────────────────────────────────────

_BIB = """@article{alpha,
  title   = {Alpha},
  author  = {A},
  year    = {},
  journal = {},
  doi     = {},
}

@article{beta,
  title   = {Beta},
  author  = {B},
  year    = {2020},
  journal = {J},
  doi     = {},
}
"""


def test_splice_replaces_single_entry() -> None:
    new = "@article{alpha,\n  title = {Alpha},\n  year  = {2019},\n}\n"
    out = augment._splice_bib(_BIB, "alpha", new, None)
    assert "year  = {2019}" in out
    assert out.count("@article{beta,") == 1
    assert "@article{alpha," in out and out.count("@article{alpha,") == 1


def test_splice_adds_and_replaces_marker() -> None:
    new = "@article{alpha,\n  title = {Alpha},\n}\n"
    once = augment._splice_bib(_BIB, "alpha", new, "zobs: no confident match")
    assert "% zobs: no confident match\n@article{alpha," in once
    # a second splice must not stack markers
    twice = augment._splice_bib(once, "alpha", new, "zobs: still nothing")
    assert twice.count("% zobs:") == 1
    assert "still nothing" in twice


def test_splice_appends_when_missing() -> None:
    new = "@article{gamma,\n  title = {Gamma},\n}\n"
    out = augment._splice_bib(_BIB, "gamma", new, None)
    assert out.endswith("@article{gamma,\n  title = {Gamma},\n}\n")
    assert "@article{alpha," in out


# ── write access ────────────────────────────────────────────────────────────


class _KeyInfoZotero:
    def __init__(self, info):
        self._info = info

    def key_info(self):
        return self._info


def test_has_write_access_user_library() -> None:
    zot = _KeyInfoZotero({"access": {"user": {"library": True, "write": True}}})
    assert augment._has_write_access(zot)
    assert augment._has_write_access(zot, "user", "123")

    no_grant = _KeyInfoZotero({"access": {"user": {}}})
    assert not augment._has_write_access(no_grant)


def test_has_write_access_group_library() -> None:
    # A group key carries no "user" grant at all, so reading the user shape
    # would wrongly report no write access.
    zot = _KeyInfoZotero(
        {"access": {"groups": {"987654": {"library": True, "write": True}}}}
    )
    assert augment._has_write_access(zot, "group", "987654")
    assert augment._has_write_access(zot, "group", 987654)
    assert not augment._has_write_access(zot)  # the old user-only lookup

    # a group the key says nothing about, with no catch-all
    assert not augment._has_write_access(zot, "group", "111111")


def test_has_write_access_group_falls_back_to_all() -> None:
    zot = _KeyInfoZotero({"access": {"groups": {"all": {"write": True}}}})
    assert augment._has_write_access(zot, "group", "987654")

    # a per-group entry takes precedence over the catch-all
    denied = _KeyInfoZotero(
        {"access": {"groups": {"987654": {}, "all": {"write": True}}}}
    )
    assert not augment._has_write_access(denied, "group", "987654")


def test_has_write_access_assumes_yes_when_key_info_fails() -> None:
    class Broken:
        def key_info(self):
            raise RuntimeError("offline")

    assert augment._has_write_access(Broken(), "group", "987654")


# ── review fixes ────────────────────────────────────────────────────────────


def test_et_al_placeholder_is_repaired() -> None:
    data = _journal([_author("Xiao", "Yang"), _author("et al.")])
    assert "creators" in augment.malformed_fields(data)
    plan = _plan(data, Metadata(authors=_NINE))
    _, new = plan.changes["creators"]
    assert [c["lastName"] for c in new] == [f for _, f in _NINE]


def test_et_al_single_field_blob_is_repaired() -> None:
    blob = {"creatorType": "author", "name": "Xiao, Yang, et al."}
    data = _journal([blob])
    plan = _plan(data, Metadata(authors=_NINE))
    _, new = plan.changes["creators"]
    assert len(new) == 9 and new[0]["lastName"] == "Xiao"


def test_et_al_blob_still_needs_first_author_match() -> None:
    data = _journal([{"creatorType": "author", "name": "Huo, Wei, et al."}])
    plan = _plan(data, Metadata(authors=_NINE))
    assert "creators" not in plan.changes


def test_low_tier_is_labelled_in_the_diff(capsys) -> None:
    data = _journal([_author("Xiao", "Yang")], pages="")
    cand = augment.Candidate(
        key="K",
        citekey="ck",
        item_type="journalArticle",
        title="",
        doi="",
        missing=[],
        malformed=[],
        item={"key": "K", "data": data},
    )
    res = Resolution(Metadata(pages="1-9"), "low", "dblp 84")
    augment.show_plans([augment.plan_changes(cand, res, _args())])
    assert "[dblp 84, low confidence]" in capsys.readouterr().out


def test_read_only_key_has_no_write_access() -> None:
    class Zot:
        def __init__(self, access):
            self.access = access

        def key_info(self):
            return {"access": {"user": self.access}}

    assert not augment._has_write_access(Zot({"library": True, "notes": True}))
    assert augment._has_write_access(Zot({"library": True, "write": True}))


def test_412_remerge_keeps_a_newly_added_editor() -> None:
    data = _journal([_author("Xiao", "Yang")])
    plan = _plan(data, Metadata(authors=_NINE))
    editor = _author("Ed", "E", ctype="editor")
    fresh_data = _journal([_author("Xiao", "Yang"), editor])
    fresh = {"key": "K", "version": 2, "data": fresh_data}
    merged = augment._remerge(fresh, plan)["data"]["creators"]
    assert merged[-1] == editor and len(merged) == 10


def test_412_remerge_leaves_concurrently_edited_authors_alone() -> None:
    data = _journal([_author("Xiao", "Yang")])
    plan = _plan(data, Metadata(authors=_NINE, pages="2-3"))
    theirs = [_author("Xiao", "Yang"), _author("Chen", "Bihuan")]
    fresh = {"key": "K", "version": 2, "data": _journal(list(theirs), pages="")}
    out = augment._remerge(fresh, plan)["data"]
    assert out["creators"] == theirs


def _run(monkeypatch, tier, *, bbt=True, **over):
    data = _journal([_author("Xiao", "Yang")], pages="")
    cand = augment.Candidate(
        key="K",
        citekey="ck",
        item_type="journalArticle",
        title="",
        doi="",
        missing=["pages"],
        malformed=[],
        item={"key": "K", "version": 1, "data": data},
    )
    calls = {"bib": 0, "push": 0}

    class Zot:
        def key_info(self):
            return {"access": {"user": {"write": True}}}

        def update_item(self, item):
            calls["push"] += 1

    cfg = {
        "library_id": "1",
        "library_type": "user",
        "api_key": "k",
        "bbt_url": "http://x" if bbt else None,
    }
    monkeypatch.setattr(augment, "load_config", lambda: cfg)
    monkeypatch.setattr(augment.zotero, "Zotero", lambda *a: Zot())
    monkeypatch.setattr(augment, "collect", lambda cfg, zot: [cand])
    monkeypatch.setattr(
        augment.md,
        "resolve",
        lambda *a, **k: Resolution(Metadata(pages="1-9"), tier, "dblp 95"),
    )

    def fake_write_bib(plans, args):
        calls["bib"] += 1
        return 1

    monkeypatch.setattr(augment, "_write_bib", fake_write_bib)
    args = _args(select="K", yes=True, **over)
    rc = augment.run_augment(args)
    return rc, calls


def test_bbt_mode_never_writes_refs_bib(monkeypatch) -> None:
    _, calls = _run(monkeypatch, "high", bbt=True)
    assert calls == {"bib": 0, "push": 1}
    _, calls = _run(monkeypatch, "high", bbt=False)
    assert calls == {"bib": 1, "push": 1}


def test_yes_holds_back_low_tier_matches(monkeypatch) -> None:
    _, calls = _run(monkeypatch, "low", bbt=False)
    assert calls["push"] == 0
