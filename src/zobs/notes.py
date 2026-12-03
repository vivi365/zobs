"""
Note sources: where paper notes, and the citekeys they carry, come from.

A note source maps Zotero item keys to notes on disk. ``zobs`` links each
matched note into ``references/notes/<source name>/<citekey>.md`` and uses the
note's citekey in refs.bib; ``zobs augment`` uses the same citekey to find the
entry. Obsidian is one source among many: any folder of markdown files whose
frontmatter carries ``citekey`` and ``zotero_key`` works the same way.

Configuration (.env):

    OBSIDIAN_NOTES=~/vault/papers
        shorthand for ZOBS_NOTES=obsidian=~/vault/papers

    ZOBS_NOTES=obsidian=~/vault/papers;foam=~/foam/refs;logs=logseq:~/graph
        ``;``-separated ``name=location`` or ``name=kind:location``. ``name``
        is the subfolder under references/notes/. ``kind`` defaults to
        ``frontmatter``. Earlier sources win when two index the same item.

Other kinds come from installed packages through the ``zobs.notes``
entry-point group. The entry point is a factory called as
``factory(name, location)`` that returns a :class:`NoteSource`:

    [project.entry-points."zobs.notes"]
    logseq = "zobs_logseq:LogseqNotes"
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from typing import Callable, NamedTuple, Protocol, runtime_checkable

import yaml

ENTRY_POINT_GROUP = "zobs.notes"
# references/notes/zotero/ holds notes exported from Zotero itself
_RESERVED = {"zotero"}
_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


class NoteSourceError(RuntimeError):
    """A note source is misconfigured or its notes cannot be read."""


@dataclass(frozen=True)
class Note:
    path: Path
    citekey: str


class Hit(NamedTuple):
    source: str  # the NoteSource's name
    note: Note


@runtime_checkable
class NoteSource(Protocol):
    """
    Anything that can say which notes belong to which Zotero items.

    ``name`` is a short folder-safe label ("obsidian"). ``index()`` returns
    ``{zotero_key: Note}`` and raises :class:`NoteSourceError` when the
    notes cannot be read at all (a missing vault must not silently turn every
    citekey back into a raw Zotero key).
    """

    name: str

    def index(self) -> dict[str, Note]: ...


# ── built-in: markdown with YAML frontmatter ────────────────────────────────


def parse_frontmatter(text: str) -> dict:
    """Parse YAML frontmatter from a markdown file."""
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    return yaml.safe_load(parts[1]) or {}


class FrontmatterNotes:
    """
    Markdown files whose frontmatter has both ``citekey`` and ``zotero_key``.

    This is what Obsidian's Zotero Integration plugin writes (with
    ``zotero_key: {{key}}`` added to the template), and what any plain
    markdown folder, Foam or Dendron workspace can carry. A note opts in by
    having ``zotero_key``; everything else in the folder is ignored.
    """

    def __init__(self, name: str, root: Path | str) -> None:
        self.name = name
        self.root = Path(root).expanduser()

    def __repr__(self) -> str:
        return f"FrontmatterNotes({self.name!r}, {str(self.root)!r})"

    def index(self) -> dict[str, Note]:
        if not self.root.exists():
            hint = (
                "\n        On macOS, grant Full Disk Access to your terminal in "
                "System Settings → Privacy & Security."
                if sys.platform == "darwin"
                else ""
            )
            raise NoteSourceError(
                f"{self.name} notes not accessible: {self.root}{hint}"
            )

        out: dict[str, Note] = {}
        unreadable = 0
        for path in sorted(self.root.rglob("*.md")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                unreadable += 1
                continue
            try:
                fm = parse_frontmatter(text)
            except yaml.YAMLError:
                print(f"  [warn] invalid frontmatter, skipped: {path}")
                continue
            if not isinstance(fm, dict):
                continue
            citekey, zotero_key = fm.get("citekey"), fm.get("zotero_key")
            if citekey and zotero_key:
                out[str(zotero_key)] = Note(path, str(citekey))
        if unreadable:
            print(f"  [warn] {unreadable} {self.name} notes unreadable (permissions?)")
        return out


BUILTIN: dict[str, Callable[[str, str], NoteSource]] = {
    "frontmatter": FrontmatterNotes,
}


# ── configuration ───────────────────────────────────────────────────────────


def available_kinds() -> dict[str, Callable[[str, str], NoteSource]]:
    """Built-in kinds plus those installed under the ``zobs.notes`` group."""
    kinds: dict[str, Callable[[str, str], NoteSource]] = dict(BUILTIN)
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        kinds.setdefault(ep.name, _lazy(ep))
    return kinds


def _lazy(ep) -> Callable[[str, str], NoteSource]:
    def factory(name: str, location: str) -> NoteSource:
        try:
            make = ep.load()
        except Exception as e:  # noqa: BLE001 - a broken plugin is a config error
            raise NoteSourceError(f"note source kind {ep.name!r}: {e}") from e
        return make(name, location)

    return factory


def _split_kind(location: str, kinds: dict) -> tuple[str, str]:
    kind, sep, rest = location.partition(":")
    # "C:\notes" or "~/a:b" are paths, not kinds: only a registered kind counts
    if sep and kind in kinds:
        return kind, rest
    return "frontmatter", location


def parse_sources(
    spec: str | None,
    obsidian: str | None = None,
    *,
    kinds: dict[str, Callable[[str, str], NoteSource]] | None = None,
) -> list[NoteSource]:
    """
    Build the configured note sources from ``ZOBS_NOTES`` (``spec``) and the
    ``OBSIDIAN_NOTES`` shorthand. Raises :class:`NoteSourceError` on a bad
    entry so misconfiguration fails before anything is synced.
    """
    kinds = available_kinds() if kinds is None else kinds
    entries: list[tuple[str, str]] = []
    if obsidian and obsidian.strip():
        entries.append(("obsidian", obsidian.strip()))
    for raw in (spec or "").split(";"):
        raw = raw.strip()
        if not raw:
            continue
        name, sep, location = raw.partition("=")
        name, location = name.strip(), location.strip()
        if not sep or not name or not location:
            raise NoteSourceError(
                f"ZOBS_NOTES entry {raw!r} should look like name=path "
                "or name=kind:location"
            )
        entries.append((name, location))

    sources: list[NoteSource] = []
    seen: set[str] = set()
    for name, location in entries:
        if not _NAME.match(name) or name.lower() in _RESERVED:
            raise NoteSourceError(
                f"note source name {name!r} must be letters, digits, - or _ "
                f"and not one of {sorted(_RESERVED)}"
            )
        if name in seen:
            raise NoteSourceError(
                f"note source {name!r} is configured twice "
                "(OBSIDIAN_NOTES is shorthand for obsidian=...)"
            )
        seen.add(name)
        kind, where = _split_kind(location, kinds)
        source = kinds[kind](name, where)
        if not isinstance(source, NoteSource):
            raise NoteSourceError(
                f"note source kind {kind!r} did not return a NoteSource "
                "(needs a .name and an .index() method)"
            )
        sources.append(source)
    return sources


def index_all(sources: list[NoteSource]) -> dict[str, Hit]:
    """
    Merge every source's index into ``{zotero_key: Hit}``. The first source
    listed wins when two of them claim the same Zotero item.
    """
    merged: dict[str, Hit] = {}
    for source in sources:
        for key, note in source.index().items():
            if key in merged:
                prev = merged[key]
                if prev.note.path != note.path:
                    print(
                        f"  [warn] {key}: note in {source.name} ignored, "
                        f"{prev.source} already has one ({prev.note.path.name})"
                    )
                continue
            merged[key] = Hit(source.name, note)
    return merged
