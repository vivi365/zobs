from __future__ import annotations

from zobs import metadata as md


def test_from_crossref_maps_fields() -> None:
    msg = {
        "DOI": "10.1145/3729378",
        "title": ["VulPA: Detecting Semantically Recurring Vulnerabilities"],
        "container-title": ["Proceedings of the ACM on Software Engineering"],
        "short-container-title": ["Proc. ACM Softw. Eng."],
        "volume": "2",
        "issue": "FSE",
        "page": "2430-2453",
        "issued": {"date-parts": [[2025, 6, 19]]},
        "publisher": "ACM",
        "ISSN": ["2994-970X"],
        "type": "journal-article",
        "author": [{"given": "Liqing", "family": "Cao"}],
    }
    m = md._from_crossref(msg)
    assert m.container_title == "Proceedings of the ACM on Software Engineering"
    assert m.container_short == "Proc. ACM Softw. Eng."
    assert (m.volume, m.issue, m.pages) == ("2", "FSE", "2430-2453")
    assert (m.year, m.month) == (2025, 6)
    assert m.work_type == "journal"
    assert m.authors == [("Liqing", "Cao")]


def test_from_dblp_conference() -> None:
    info = {
        "title": "MVP: Detecting Vulnerabilities using Patch-Enhanced Signatures.",
        "venue": "USENIX Security Symposium",
        "pages": "1165-1182",
        "year": "2020",
        "type": "Conference and Workshop Papers",
        "authors": {"author": [{"text": "Yang Xiao 0001"}, {"text": "Bihuan Chen"}]},
    }
    m = md._from_dblp(info)
    assert m.container_title == "USENIX Security Symposium"
    assert m.pages == "1165-1182"
    assert m.year == 2020
    assert m.work_type == "conference"
    assert m.authors[0] == ("Yang", "Xiao")  # homonym suffix stripped


def test_from_openalex_biblio_pages() -> None:
    work = {
        "id": "https://openalex.org/W123",
        "title": "A Vulnerability Taxonomy Methodology",
        "publication_year": 2005,
        "biblio": {"volume": "3", "issue": "1", "first_page": "49", "last_page": "62"},
        "primary_location": {"source": {"display_name": "WISA", "issn": ["1234-5678"]}},
        "type": "article",
        "authors": [],
        "authorships": [{"author": {"display_name": "Marco Vandenberghe"}}],
    }
    m = md._from_openalex(work)
    assert m.pages == "49-62"
    assert m.container_title == "WISA"
    assert m.authors == [("Marco", "Vandenberghe")]


def test_from_openalex_captures_id_and_references() -> None:
    work = {
        "id": "https://openalex.org/W2741809807",
        "title": "VUDDY",
        "cited_by_count": 412,
        "referenced_works": [
            "https://openalex.org/W123",
            "https://openalex.org/W456",
        ],
    }
    m = md._from_openalex(work)
    assert m.openalex_id == "W2741809807"
    assert m.referenced_works == ["W123", "W456"]
    assert m.cited_by_count == 412
    # citation-graph fields must not make an otherwise empty record look
    # populated to augment
    assert m.is_empty()


def test_openalex_by_ids_batches_at_fifty() -> None:
    cache = FakeCache({"openalex_id:": {"results": []}})
    md.openalex_by_ids([f"W{i}" for i in range(1, 121)], cache)
    assert len(cache.urls) == 3  # 50 + 50 + 20, not 120 requests
    assert len(cache.urls[0].split("openalex_id:")[1].split("&")[0].split("|")) == 50


def test_arxiv_id_of_variants() -> None:
    assert md.arxiv_id_of({"archiveID": "arXiv:2607.12316"}) == "2607.12316"
    assert md.arxiv_id_of({"DOI": "10.48550/arXiv.2401.01234"}) == "2401.01234"
    assert (
        md.arxiv_id_of({"url": "https://arxiv.org/abs/2401.09999v2"}) == "2401.09999v2"
    )
    assert md.arxiv_id_of({"DOI": "10.1145/3729378"}) is None


def test_is_datacite_doi() -> None:
    assert md.is_datacite_doi("10.48550/arXiv.2607.12316")
    assert md.is_datacite_doi("10.5281/zenodo.123")
    assert not md.is_datacite_doi("10.1145/3729378")


def test_score_matches_on_title_author_year() -> None:
    cand = md.Metadata(
        title="MVP: Detecting Vulnerabilities using Patch-Enhanced Vulnerability Signatures",
        year=2020,
        authors=[("Yang", "Xiao")],
    )
    data = {
        "title": "MVP: Detecting Vulnerabilities using Patch-Enhanced Vulnerability Signatures",
        "date": "2020",
        "creators": [
            {"creatorType": "author", "firstName": "Yang", "lastName": "Xiao"}
        ],
    }
    m = md.score(cand, data, 2020)
    assert m.ratio >= 95 and m.author_ok and m.year_ok and m.key_ok
    assert m.high


def test_score_key_term_gate_rejects_wrong_system() -> None:
    # MOVERY item vs a VUDDY candidate: overlapping words, same first author
    # surname, but the "MOVERY" key term is absent from the candidate title.
    cand = md.Metadata(
        title="VUDDY: A Scalable Approach for Vulnerable Code Clone Discovery",
        year=2017,
        authors=[("Seunghoon", "Woo")],
    )
    data = {
        "title": "MOVERY: A Precise Approach for Modified Vulnerable Code Clone Detection",
        "date": "",
        "creators": [
            {"creatorType": "author", "firstName": "Seunghoon", "lastName": "Woo"}
        ],
    }
    m = md.score(cand, data, None)
    assert not m.key_ok and not m.high and not m.plausible


class FakeCache:
    """Serves canned JSON keyed by a substring of the request URL."""

    def __init__(self, routes: dict[str, object]) -> None:
        self.routes = routes
        self.refresh = False
        self.urls: list[str] = []

    def _match(self, url: str):
        self.urls.append(url)
        for frag, payload in self.routes.items():
            if frag in url:
                return payload
        return None

    def fetch_json(self, url, **kw):
        return self._match(url)

    def fetch_text(self, url, **kw):
        return self._match(url)


def test_resolve_prefers_crossref_doi() -> None:
    cache = FakeCache(
        {
            "api.crossref.org/works/10.1145": {
                "message": {
                    "DOI": "10.1145/3729378",
                    "title": ["VulPA"],
                    "container-title": ["Proc. ACM Softw. Eng."],
                    "volume": "2",
                    "page": "2430-2453",
                    "issued": {"date-parts": [[2025, 6]]},
                    "type": "journal-article",
                    "author": [{"given": "Liqing", "family": "Cao"}],
                }
            }
        }
    )
    res = md.resolve(
        {"title": "VulPA", "DOI": "10.1145/3729378", "date": ""},
        sources=["crossref", "dblp"],
        cache=cache,
        min_ratio=93,
    )
    assert res.tier == "exact"
    assert res.metadata.volume == "2"


def test_resolve_no_match_returns_none() -> None:
    cache = FakeCache({})
    res = md.resolve(
        {"title": "Totally Unindexed Blog Post", "date": "", "DOI": ""},
        sources=["crossref", "dblp", "openalex"],
        cache=cache,
        min_ratio=93,
    )
    assert res.tier == "none" and res.metadata is None


def test_item_authors_reads_single_field_creators() -> None:
    data = {
        "title": "Foo bar baz",
        "creators": [
            {"creatorType": "author", "name": "Yang Xiao"},
            {"creatorType": "author", "name": "Chen, Bihuan"},
            {"creatorType": "author", "lastName": "et al."},
        ],
    }
    assert md.item_authors(data) == [("Yang", "Xiao"), ("Bihuan", "Chen")]
    cand = md.Metadata(title="Foo bar baz", authors=[("Yang", "Xiao")])
    assert md.score(cand, data, None).author_ok


_ARXIV_ERROR = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/api/errors#incorrect_id_format_for_2401.1234</id>
    <title>Error</title>
    <summary>incorrect id format for 2401.1234</summary>
    <author><name>arXiv api core</name></author>
  </entry>
</feed>"""


def test_arxiv_error_entry_is_not_a_match() -> None:
    class Cache(FakeCache):
        dropped: list[str] = []

        def drop(self, url):
            self.dropped.append(url)

    cache = Cache({"export.arxiv.org": _ARXIV_ERROR})
    assert md.arxiv_by_id("2401.1234", cache) is None
    assert cache.dropped  # the error body is not kept in the cache
    res = md.resolve(
        {"title": "T", "url": "https://arxiv.org/abs/2401.1234", "date": ""},
        sources=["arxiv"],
        cache=cache,
        min_ratio=93,
    )
    assert res.metadata is None


def test_from_openalex_unescapes_html_in_text() -> None:
    work = {
        "id": "https://openalex.org/W1",
        "title": "Finding <i>in vivo</i> bugs &amp; fixes",
        "primary_location": {
            "source": {
                "display_name": "IEEE Symposium on Security and Privacy (S&amp;P)",
                "host_organization_name": "Institute of Electrical &amp; Electronics",
            }
        },
        "authorships": [{"author": {"display_name": "Ana  Mar&iacute;a Ruiz"}}],
    }
    m = md._from_openalex(work)
    assert m.title == "Finding in vivo bugs & fixes"
    assert m.container_title == "IEEE Symposium on Security and Privacy (S&P)"
    assert m.publisher == "Institute of Electrical & Electronics"
    assert m.authors == [("Ana María", "Ruiz")]


def test_clean_keeps_real_angle_brackets() -> None:
    # regression: unescaping before stripping tags turned "x &lt; y and
    # z &gt; w" into a fake tag and deleted the middle of the title
    assert md._clean("Proving x &lt; y and z &gt; w") == "Proving x < y and z > w"
    assert md._clean("Generic &lt;T&gt; bounds") == "Generic <T> bounds"
    assert md._clean("<i>in vivo</i> &amp; more") == "in vivo & more"
    assert md._clean("&lt;i&gt;in vitro&lt;/i&gt; tests") == "in vitro tests"
    assert md._clean("H<sub>2</sub>O") == "H2O"
