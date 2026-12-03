# zobs

Sync a Zotero selection (collection or tag) and your paper notes (Obsidian or
any other notes folder) into your project workspace.

- Symlinks PDFs from local Zotero storage into `references/papers/`
- Generates `references/refs.bib`
- Links paper notes into `references/notes/` (from Obsidian, other note sources, or Zotero's built-in notes)

## Setup and Usage

```bash
uv add zobs
```

Use the `.env.example` to create your `.env` config


| Variable | Required | Description |
|---|---|---|
| `ZOTERO_USER_ID` | yes (type=user) | Numeric Zotero user ID (visible in your Zotero profile URL) |
| `ZOTERO_API_KEY` | yes | Create at zotero.org/settings/keys |
| `ZOTERO_LIBRARY_TYPE` | no | `user` (default) or `group` (see below) |
| `ZOTERO_GROUP_ID` | yes (type=group) | Numeric Zotero group ID |
| `ZOTERO_SYNC_MODE` | no | `collection` (default) or `tag` |
| `ZOTERO_COLLECTION` | yes (mode=collection) | Collection name or 8-char key (ID) to sync |
| `ZOTERO_TAG` | yes (mode=tag) | Tag name or comma-separated list (AND logic) |
| `ZOTERO_STORAGE` | no | Path to Zotero local storage (default: `~/Zotero/storage`) |
| `ZOTERO_BBT_URL` | no | Better BibTeX local export URL (overrides built-in BibTeX generation) |
| `OBSIDIAN_NOTES` | no | Path to your Obsidian paper-summaries folder (see below) |
| `ZOBS_NOTES` | no | More note sources, `name=path;name=path` (see below) |

> API key and user ID are retrieved from [zotero.org/settings/keys](https://www.zotero.org/settings/keys). The collection id can be seen in the last part of URL in the Zotero web interface, e.g. `https://www.zotero.org/<username>/collections/<collection-id>/collection` or simply use the plaintext leaf-level name. For tag mode, set `ZOTERO_SYNC_MODE=tag` and provide one or more tags in `ZOTERO_TAG` (comma-separated; AND logic).

Sync pdfs and notes:
```bash
uv run zobs
```

---

## Group libraries

By default `zobs` syncs your personal library. To sync a shared group library
instead, set the library type and the group ID:

```
ZOTERO_LIBRARY_TYPE=group
ZOTERO_GROUP_ID=1234567
```

The group ID is the number in the group URL,
`https://www.zotero.org/groups/<group-id>/<group-name>`. In group mode
`ZOTERO_USER_ID` is not used and does not need to be set; `ZOTERO_API_KEY`
is still required, and it must be a key with access to that group.
`ZOTERO_COLLECTION` and `ZOTERO_TAG` then refer to collections and tags in
the group library.

Everything else works the same. Group attachments live in the same local
`~/Zotero/storage` folder as personal ones, so `ZOTERO_STORAGE` is unchanged.
`zobs augment` writes back to the group when the API key has write access
to it.

---

## Augmenting incomplete entries

`zobs augment` looks for refs.bib entries that are missing what an IEEE citation
needs (venue, year, pages, DOI, the full author list) and fills them in from
public bibliographic data. It updates `refs.bib`. If `ZOTERO_API_KEY` can write, it also saves the
same fields to Zotero so the next sync keeps them.

```bash
uv run zobs augment              # pick which incomplete entries to fill, interactively
uv run zobs augment --dry-run    # show what would change, write nothing
uv run zobs augment --json       # list incomplete entries as JSON (for scripts / agents)
uv run zobs augment --select KEY1,KEY2   # target specific Zotero keys or citekeys
```

By default it lists only the incomplete entries, with every one checked; uncheck
any you want to skip. A field that already has a sensible value is left alone
unless you pass `--overwrite`.

### Truncated author lists

An item added by a browser button or a PDF drop often keeps only the first
author, so a nine-author paper cites one name. `zobs augment` extends the list
from whichever source it matched. Because rewriting authorship off a bad match
is worse than leaving a short list alone, it only does this for a DOI or
high-confidence match, only when the result is strictly longer, and only when
every author already listed appears in the result and the first author still
matches. Editors and translators are kept. Pass `--no-fix-authors` to turn it
off.

An author literally recorded as `et al.` counts as malformed, so those entries
show up in the default list. A short-but-clean list looks complete and is not
guessed at; run `zobs augment --all` to have those checked too.

### How an entry is resolved

If the entry has a DOI, `zobs augment` reads it directly and uses that. Normal
DOIs come from Crossref; arXiv and Zenodo DOIs (`10.48550`, `10.5281`) come from
DataCite.

If there is no DOI, `zobs augment` searches by title. It tries DBLP first
(DBLP has the best coverage of USENIX, NDSS, S&P and CS venues generally), then
Crossref, then OpenAlex, then arXiv, and stops at the first good result.

A result is good when the title is close enough, the first author's surname
matches, and the year is within one. If the entry title starts with a tool name
like `MOVERY:`, that name must also appear in the result; this is what stops a
`MOVERY` entry from being filled in with the `VUDDY` paper. Pass
`--sources dblp,crossref,openalex` to shorten or reorder the list.

If no source returns a good result, `zobs augment` leaves the entry as it is and
writes a `% zobs: no confident match ...` line above it in `refs.bib`.

Set `ZOBS_CONTACT_EMAIL` to your own email address to join the Crossref "polite
pool" (Crossref asks for a contact address and gives those requests better rate
limits). It is optional and off by default.

Add `references/.zobs-cache` to `.gitignore`; that is where `zobs augment` keeps
its cache of API responses.

---

## Finding papers you are missing

`zobs discover` reads the reference list of every paper in your selection and
looks for papers that several of them cite but that you do not have. If five of
your sixty papers cite something and you have never added it, that is usually
worth a look. This is backward snowballing, done for you.

```bash
uv run zobs discover                  # ranked list of what you are missing
uv run zobs discover --min-count 4    # only things cited by 4+ of your papers
uv run zobs discover --limit 50       # show more
uv run zobs discover --json           # same results as JSON, for scripts / agents
```

Output looks like this:

```
Resolved 54/61 selection items; 48 distinct papers had reference data (1904 references read).

25 papers cited by at least 2 of your papers but not in your collection:

   1. CP-Miner: finding copy-paste and related bugs in large-scale software code
      Li et al. 2006 · IEEE Transactions on Software Engineering
      https://doi.org/10.1109/tse.2006.28
      cited by 3 of your papers (614 globally):
        jangReDeBug2012, kimVUDDY2017, liVulPecker2016
```

Each block is one paper you do not have: its full title, who wrote it and
where, and a link to open it. The citekeys under "cited by" are your own papers
that cite it, so you can check the suggestion instead of taking it on faith.
"globally" is its citation count everywhere.

Results are not ranked by raw count. Raw count puts the famous papers on top,
and those are usually the ones you have already decided to skip. A paper cited
by 5 of your 60 with 200 citations worldwide ranks above one cited by the same 5
with 40,000, because the first is specific to what you are reading and the
second is cited by everyone.

The first line is the honest version of how much was actually read. OpenAlex
does not have reference lists for every paper, and its coverage of USENIX and
NDSS is thinner than its coverage of ACM and IEEE, so a short list sometimes
means missing data rather than nothing to find.

### Seeing the last list again

```bash
uv run zobs discover --last           # reprint it, exactly as shown
uv run zobs discover --last --json    # the same, as JSON
```

This reads the saved run from disk: no Zotero or network calls, so it is
instant and works offline.

### Dismissing suggestions

Use the row numbers from the last run:

```bash
uv run zobs discover --ignore 3          # one row
uv run zobs discover --ignore 1-25       # the whole list you just saw
uv run zobs discover --ignore 2,5,7-9    # a mix
```

Or name a paper directly with its DOI, OpenAlex id, or the printed link:

```bash
uv run zobs discover --ignore 10.1109/tse.2006.28
```

Either way the papers go into `references/.zobs-ignore` and will not come back.
Row numbers always mean the list the last `zobs discover` printed, and a number
that run did not show is an error, not a guess. Unlike the cache, the ignore
file is meant to be committed, so a decision you make once holds on every
machine.

`zobs discover` only reads. It does not add anything to Zotero, touch
`refs.bib`, or download PDFs. It shares the cache with `zobs augment`, so if you
have already run `augment` over the collection most of the lookups are free.

---

## Notes integration (optional)

Without a note source, the package still works: PDFs sync, `refs.bib` is
generated using raw 8-char Zotero keys as citekeys, and any notes written
directly in Zotero (child notes on items) are exported to `references/notes/zotero/`.

If `ZOTERO_BBT_URL` is set, `refs.bib` is pulled from Better BibTeX instead of
being generated by `zobs`.

With a note source, the package additionally:

- Reads citekeys from your notes (Better BibTeX author-year format)
- Symlinks matching notes into `references/notes/<source>/`

Obsidian is the common case and has its own setting, `OBSIDIAN_NOTES`.
Other tools work through `ZOBS_NOTES` (see
[Other note sources](#other-note-sources)).

### Obsidian: required plugin

Notes must be imported into Obsidian via the
[Zotero Integration](https://github.com/mgmeyers/obsidian-zotero-integration)
plugin (by mgmeyers).

Only notes with `zotero_key` set in the frontmatter are linked. This keeps
`references/notes/` scoped to the current project, not your entire vault.

Add `zotero_key` to your plugin template (e.g. `templates/zoterosummary.md`):

```yaml
---
citekey: {{citekey}}
zotero_key: {{key}}
---
```

Existing notes without the field can have it added manually.

### Other note sources

Any folder of markdown notes works the same way, as long as each note's
frontmatter has `citekey` and `zotero_key` (Foam, Dendron, a plain folder).
List them in `ZOBS_NOTES`, separated by `;`:

```bash
ZOBS_NOTES=foam=~/foam/papers;reading=~/notes/reading
```

Each name becomes a folder under `references/notes/`. `OBSIDIAN_NOTES=path`
is shorthand for `obsidian=path`. If two sources have a note for the same
paper, the one listed first wins (Obsidian comes first).

Notes stored some other way (Logseq properties, a database, a web app) need a
small plugin. Install a package that registers a factory under the
`zobs.notes` entry-point group, then name its kind before the location:

```toml
# the plugin's pyproject.toml
[project.entry-points."zobs.notes"]
logseq = "zobs_logseq:LogseqNotes"
```

```bash
ZOBS_NOTES=logseq=logseq:~/graph
```

The factory is called as `factory(name, location)` and returns an object
with a `name` and an `index()` method that maps Zotero keys to
`zobs.notes.Note(path, citekey)`. See `src/zobs/notes.py`.

### Citekeys in refs.bib

When a note is linked, `zobs` reads the `citekey` field from its frontmatter
and uses that as the citekey in `refs.bib`. Without a note, the raw 8-char
Zotero key is used instead (e.g. `AB12CD34`).

---

## Design

PDFs and notes are symlinked, not copied. Zotero owns the PDFs, your notes tool owns
the notes and this connects those to your writing/experiment workspace. Symlinks are machine-local (gitignored), so each machine runs `get-papers` once to materialise them. The only committed output is `references/refs.bib`.

---

## New project pipeline

1. `uv init my-project && cd my-project`
2. `uv add zobs`
3. Copy `.env.example`, fill in credentials
4. Add `references/papers/`, `references/notes/`, `references/.zobs-cache/`, `.env` to `.gitignore`
5. `uv run zobs`
