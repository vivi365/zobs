"""
zobs — Zotero + notes sync for research projects.

Syncs PDFs and a .bib file from a Zotero collection, and links matching
paper notes (Obsidian or any other configured note source, see notes.py)
into references/notes/ using the cite key each note carries.

Configuration (via .env in the project root):
    ZOTERO_USER_ID    — numeric Zotero user ID (library type user)
    ZOTERO_API_KEY    — Zotero API key
    ZOTERO_LIBRARY_TYPE — library to sync: user (default) or group
    ZOTERO_GROUP_ID   — numeric Zotero group ID (library type group)
    ZOTERO_SYNC_MODE  — selection mode: collection (default) or tag
    ZOTERO_COLLECTION — collection name or 8-char key (mode=collection)
    ZOTERO_TAG        — tag name or comma-separated list (mode=tag)
    ZOTERO_STORAGE    — path to Zotero storage dir (default: ~/Zotero/storage)
    ZOTERO_BBT_URL    — Better BibTeX local export URL (optional)
    OBSIDIAN_NOTES    — path to Obsidian paper-summaries folder (optional)
    ZOBS_NOTES        — further note sources, name=path;... (optional)
"""

import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from dotenv import load_dotenv
from pyzotero import zotero, errors as zotero_errors

from zobs import notes
from zobs.notes import Hit, NoteSourceError
from zobs.selector import SelectorError, ZoteroClient, _is_missing, parse_selector

# Config

ITEM_TYPES = (
    "journalArticle || conferencePaper || preprint || report || webpage || book"
)


def load_config() -> dict:
    """Load and validate configuration from .env in the current working directory."""
    load_dotenv(Path.cwd() / ".env")

    type_raw = os.environ.get("ZOTERO_LIBRARY_TYPE")
    library_type = "user" if _is_missing(type_raw) else type_raw.strip().lower()
    if library_type not in {"user", "group"}:
        print(
            f"[error] Invalid ZOTERO_LIBRARY_TYPE '{library_type}'. "
            "Expected 'user' or 'group'."
        )
        print("        Copy .env.example to .env and fill in your credentials.")
        sys.exit(1)

    # A group library is addressed by its group ID; the personal user ID is
    # irrelevant there, so don't demand it.
    id_var = "ZOTERO_GROUP_ID" if library_type == "group" else "ZOTERO_USER_ID"
    required = (id_var, "ZOTERO_API_KEY")
    raw_values = {k: os.environ.get(k) for k in required}
    missing = [k for k, v in raw_values.items() if _is_missing(v)]
    if missing:
        print(f"[error] Missing required .env variables: {', '.join(missing)}")
        print("        Copy .env.example to .env and fill in your credentials.")
        sys.exit(1)

    try:
        selector = parse_selector(os.environ)
    except SelectorError as e:
        print(f"[error] {e}")
        print("        Copy .env.example to .env and fill in your credentials.")
        sys.exit(1)

    try:
        note_sources = notes.parse_sources(
            os.environ.get("ZOBS_NOTES"), os.environ.get("OBSIDIAN_NOTES")
        )
    except NoteSourceError as e:
        print(f"[error] {e}")
        sys.exit(1)

    bbt_url_raw = os.environ.get("ZOTERO_BBT_URL")
    bbt_url_raw = bbt_url_raw.strip() if bbt_url_raw else None
    return {
        "library_id": raw_values[id_var].strip(),
        "library_type": library_type,
        "api_key": raw_values["ZOTERO_API_KEY"].strip(),
        "selector": selector,
        "storage": Path(
            os.environ.get("ZOTERO_STORAGE", Path.home() / "Zotero" / "storage")
        ),
        "notes": note_sources,
        "bbt_url": bbt_url_raw,
    }


# Helpers


def slugify(title: str) -> str:
    """Make a filename-safe slug from a title."""
    return (
        "".join(c if c.isalnum() or c in " -_" else "" for c in title)
        .strip()
        .replace(" ", "_")[:80]
    )


_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")


def year_from_date(date: str | None) -> str:
    """
    Extract a 4-digit year from a Zotero date string.

    Zotero stores dates free-form: "2025", "2025-06-19", "June 2025",
    "2026-07-15T00:22:32Z", "forthcoming", "". Returns "" when there is
    no year to find (the old ``date[:4]`` turned "June 2025" into "June").
    """
    if not date:
        return ""
    match = _YEAR_RE.search(date)
    return match.group(0) if match else ""


def html_to_text(html: str) -> str:
    """Strip HTML tags for basic Zotero note content."""
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def build_zotero_note(notes: list[dict], cite_key: str) -> str | None:
    """
    Render the first child note of a Zotero item as markdown.
    Returns None if the item has no note content.
    """
    if not notes:
        return None
    content = notes[0].get("data", {}).get("note", "").strip()
    if not content:
        return None
    return f"# {cite_key}\n\n*Imported from Zotero*\n\n{html_to_text(content)}\n"


def fetch_bbt_bib(url: str) -> str:
    """Fetch a Better BibTeX export from the local HTTP endpoint."""
    req = urllib.request.Request(url, headers={"User-Agent": "zobs/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.read().decode(charset)
    except urllib.error.URLError as e:
        raise RuntimeError(f"Better BibTeX export failed: {e}") from e


_ARXIV_ID_RE = re.compile(
    r"arxiv[:/ ]\s*([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)", re.IGNORECASE
)


def arxiv_id_from_item(data: dict) -> str:
    """Best-effort arXiv id from a Zotero item's archiveID / url / DOI."""
    for key in ("archiveID", "url", "DOI"):
        match = _ARXIV_ID_RE.search(str(data.get(key) or ""))
        if match:
            return match.group(1)
    return ""


def _emit_entry(entry_type: str, cite_key: str, fields: list[tuple[str, str]]) -> str:
    width = max(len(name) for name, _ in fields)
    lines = [f"@{entry_type}{{{cite_key},"]
    for name, value in fields:
        lines.append(f"  {name.ljust(width)} = {{{value}}},")
    return "\n".join(lines) + "\n}\n"


def build_bib_entry(item: dict, cite_key: str) -> str:
    """
    Build a BibTeX entry from a Zotero item.

    Core fields (title, author, venue, year, doi) are always written, even
    when empty, as placeholders. Fields that only ``zobs augment`` fills in
    (volume, issue, pages, publisher, place) appear once they have a value.
    """
    data = item["data"]
    creators = data.get("creators", [])
    item_type = (data.get("itemType") or "").strip()

    def fmt_author(a: dict) -> str:
        last = a.get("lastName", "")
        first = a.get("firstName", "")
        if first:
            return f"{last}, {first}"
        return f"{{{last}}}"

    author_str = (
        " and ".join(
            fmt_author(a) for a in creators if a.get("creatorType") == "author"
        )
        or "Unknown"
    )
    year = year_from_date(data.get("date"))
    title = data.get("title", "")
    doi = data.get("DOI", "")

    if item_type == "conferencePaper":
        entry_type = "inproceedings"
        venue = (
            data.get("proceedingsTitle")
            or data.get("conferenceName")
            or data.get("publicationTitle")
            or ""
        )
        ordered = [
            ("title", title, True),
            ("author", author_str, True),
            ("booktitle", venue, True),
            ("year", year, True),
            ("volume", data.get("volume", ""), False),
            ("pages", data.get("pages", ""), False),
            ("publisher", data.get("publisher", ""), False),
            ("address", data.get("place", ""), False),
            ("doi", doi, True),
        ]
    else:
        entry_type = "article"
        journal = data.get("publicationTitle", "") or ""
        if item_type == "preprint" and not journal:
            arxiv = arxiv_id_from_item(data)
            journal = f"arXiv preprint arXiv:{arxiv}" if arxiv else "Preprint"
        ordered = [
            ("title", title, True),
            ("author", author_str, True),
            ("year", year, True),
            ("journal", journal, True),
            ("volume", data.get("volume", ""), False),
            ("number", data.get("issue", ""), False),
            ("pages", data.get("pages", ""), False),
            ("publisher", data.get("publisher", ""), False),
            ("doi", doi, True),
        ]

    fields = [(name, value) for name, value, always in ordered if always or value]
    return _emit_entry(entry_type, cite_key, fields)


def generate_bib(entries: list[tuple[dict, str]]) -> str:
    """Render a full .bib document from ``(zotero_item, cite_key)`` pairs."""
    return "\n".join(build_bib_entry(item, cite_key) for item, cite_key in entries)


def cite_key_for(data: dict, zotero_key: str, note_index: dict[str, Hit]) -> str:
    """The citekey zobs uses for an item: its note's, else Zotero's own."""
    hit = note_index.get(zotero_key)
    return hit.note.citekey if hit else citation_key_from_item(data, zotero_key)


def load_note_index(sources: list) -> dict[str, Hit]:
    """Index every configured note source, or exit on an unreadable one."""
    if not sources:
        return {}
    print("Scanning notes (" + ", ".join(s.name for s in sources) + ")...")
    try:
        index = notes.index_all(sources)
    except NoteSourceError as e:
        print(f"[error] {e}")
        sys.exit(1)
    print(f"  Found {len(index)} notes with zotero_key.\n")
    return index


def citation_key_from_item(data: dict, zotero_key: str) -> str:
    """Prefer Better BibTeX citation key when present; fallback to Zotero key."""
    cite_key = data.get("citationKey")
    if cite_key:
        return str(cite_key)
    extra = str(data.get("extra", ""))
    for line in extra.splitlines():
        if ":" not in line:
            continue
        label, value = line.split(":", 1)
        if label.strip().lower() == "citation key" and value.strip():
            return value.strip()
    return zotero_key


# Main


def main() -> None:
    cfg = load_config()

    repo_root = Path.cwd()
    papers_dir = repo_root / "references" / "papers"
    notes_dir = repo_root / "references" / "notes"
    bib_file = repo_root / "references" / "refs.bib"

    papers_dir.mkdir(parents=True, exist_ok=True)
    notes_dir.mkdir(parents=True, exist_ok=True)

    # Note sources (Obsidian, ...)
    sources = cfg["notes"]
    note_index = load_note_index(sources)
    for source in sources:
        (notes_dir / source.name).mkdir(parents=True, exist_ok=True)

    # Zotero sync
    zot: ZoteroClient = zotero.Zotero(
        cfg["library_id"], cfg["library_type"], cfg["api_key"]
    )
    try:
        items, children_by_parent = cfg["selector"].fetch_items(zot, ITEM_TYPES)
    except ValueError as e:
        print(f"[error] {e}")
        sys.exit(1)
    except RuntimeError as e:
        print(f"[error] {e}")
        sys.exit(1)
    except zotero_errors.HTTPError as e:
        print("[error] Zotero API error while fetching items.")
        print(f"        {e}")
        sys.exit(1)

    bib_entries: list[tuple[dict, str]] = []
    synced, migrated, skipped = 0, 0, 0
    notes_linked, notes_unlinked, notes_missing = 0, 0, 0
    expected_pdfs: set[str] = set()
    expected_zotero_notes: set[str] = set()
    linked_notes: dict[str, set[Path]] = {s.name: set() for s in sources}

    for item in items:
        data = item["data"]
        title = data.get("title", "untitled")
        zotero_key = data.get("key")

        hit = note_index.get(zotero_key)
        cite_key = cite_key_for(data, zotero_key, note_index)
        if hit:
            linked_notes[hit.source].add(hit.note.path.resolve())

        slug_title = slugify(title)
        dest = papers_dir / f"{cite_key}_{slug_title}.pdf"
        old_dest = papers_dir / f"{zotero_key}_{slug_title}.pdf"
        expected_pdfs.add(dest.name)
        expected_zotero_notes.add(f"{cite_key}.md")

        # ── PDF ───────────────────────────────────────────────────────────────
        item_children = children_by_parent.get(zotero_key, [])

        def is_pdf_attachment(att: dict) -> bool:
            data = att.get("data", {})
            if data.get("itemType") != "attachment":
                return False
            content_type = str(data.get("contentType", "")).lower()
            filename = str(data.get("filename", "")).lower()
            return content_type in {
                "application/pdf",
                "application/x-pdf",
            } or filename.endswith(".pdf")

        pdf = next((a for a in item_children if is_pdf_attachment(a)), None)

        if pdf is None:
            print(f"  [skip] no PDF: {title[:60]}")
            skipped += 1
        elif dest.exists() or dest.is_symlink():
            print(f"  [ok]   {dest.name}")
            skipped += 1
        elif old_dest.exists() or old_dest.is_symlink():
            old_dest.rename(dest)
            print(f"  [migr] {old_dest.name} -> {dest.name}")
            migrated += 1
        else:
            att_key = pdf["data"]["key"]
            local_dir = cfg["storage"] / att_key
            pdfs = list(local_dir.glob("*.pdf")) if local_dir.exists() else []
            if pdfs:
                dest.symlink_to(pdfs[0])
                print(f"  [link] {dest.name}")
                synced += 1
            else:
                print(f"  [skip] not local yet: {title[:60]}")
                skipped += 1

        # Note: from a note source, else the Zotero item's own child note
        if hit:
            note_dest = notes_dir / hit.source / f"{cite_key}.md"
            if not (note_dest.exists() or note_dest.is_symlink()):
                note_dest.symlink_to(hit.note.path)
                print(f"  [note] {cite_key}.md ({hit.source})")
                notes_linked += 1
        else:
            # Fallback: note written directly on the Zotero item
            child_notes = [
                c for c in item_children if c.get("data", {}).get("itemType") == "note"
            ]
            zotero_note = build_zotero_note(child_notes, cite_key)
            if zotero_note:
                (notes_dir / "zotero").mkdir(parents=True, exist_ok=True)
                note_dest = notes_dir / "zotero" / f"{cite_key}.md"
                note_dest.write_text(zotero_note)
                print(f"  [note] {cite_key}.md (zotero)")
                notes_linked += 1
            else:
                notes_missing += 1

        if not cfg["bbt_url"]:
            bib_entries.append((item, cite_key))

    # Remove PDFs and Zotero notes no longer in the selection
    pdfs_unlinked = 0
    for link in papers_dir.iterdir():
        if link.is_symlink() and link.name not in expected_pdfs:
            link.unlink()
            print(f"  [unlink] {link.name} (not in selection)")
            pdfs_unlinked += 1

    zotero_notes_dir = notes_dir / "zotero"
    if zotero_notes_dir.exists():
        for f in zotero_notes_dir.iterdir():
            if f.name not in expected_zotero_notes:
                f.unlink()
                print(f"  [unlink] {f.name} (not in selection)")
                notes_unlinked += 1

    # Remove note symlinks not belonging to the current selection
    for source in sources:
        for link in (notes_dir / source.name).iterdir():
            if not link.is_symlink():
                continue
            if not link.exists() or link.resolve() not in linked_notes[source.name]:
                link.unlink()
                print(f"  [unlink] {link.name} (not in selection)")
                notes_unlinked += 1

    if cfg["bbt_url"]:
        bib_text = fetch_bbt_bib(cfg["bbt_url"])
        bib_file.write_text(bib_text)
        bib_summary = "refs.bib updated (Better BibTeX export)."
    else:
        bib_file.write_text(generate_bib(bib_entries))
        bib_summary = f"refs.bib updated ({len(bib_entries)} entries)."

    notes_summary = f", {notes_linked} notes linked, {notes_unlinked} unlinked, {notes_missing} no note"
    print(
        f"\nDone: {synced} new, {migrated} migrated, {skipped} skipped, {pdfs_unlinked} PDFs removed{notes_summary}. {bib_summary}"
    )
