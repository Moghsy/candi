#!/usr/bin/env python3
"""candi: validate flashcards and save them to Anki (tanki), served over stdio MCP.

Standard library only. Every change goes through the AnkiConnect API: the one already
answering (Anki desktop with the add-on, `tanki serve`, or tanki's TUI with
[connect] in_tui = true), or else a private `tanki serve` started for the call, which
needs the collection to be closed.

A local ledger (SQLite) remembers which Anki note each card became, so saving the same
cards again updates them in place, and every save is a batch that undo_import reverts.

Environment (all optional):
  CANDI_ANKICONNECT_URL   default http://127.0.0.1:8765
  CANDI_ANKICONNECT_KEY   AnkiConnect api key, if one is set
  CANDI_BACKEND           auto (default) | ankiconnect | tanki
  CANDI_TANKI             tanki binary, default "tanki"
  CANDI_ANKI_BASE         Anki base folder (else ANKI_BASE, XDG_DATA_HOME/Anki2, ~/.local/share/Anki2)
  CANDI_PROFILE           Anki profile name (else tanki's last profile, else the only one)
  CANDI_TANKI_CONFIG      tanki config (else XDG_CONFIG_HOME/tanki/config.toml)
  CANDI_NOTETYPE          default Candi (created on first save: Front, Back, Source + styling).
                          For another note type, CANDI_FRONT_FIELD / CANDI_BACK_FIELD /
                          CANDI_SOURCE_FIELD name its fields (default Front / Back / Source)
  CANDI_DB                the ledger, default ~/.local/share/candi/candi.db
  CANDI_RECORDS_DIR       where inline cards are appended as .txt, default ~/.local/share/candi/records
  CANDI_TERMINAL_CMD      launcher template for open_tanki, e.g. "foot -e {cmd}"
"""

import html
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime

SERVER_NAME = "candi"
SERVER_VERSION = "0.2.0"
DEFAULT_PROTOCOL = "2025-06-18"

TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*(::[a-z0-9][a-z0-9_-]*)*$")
WIKILINK_RE = re.compile(r"\[\[[^\]]*\]\]")
MD_LINK_RE = re.compile(r"\[[^\]\n]+\]\([^)\s]+\)")
DOLLAR_MATH_RE = re.compile(r"\$\$|(?<![\\$\w])\$(?=\S)[^$\n]+?(?<=\S)\$(?!\w)")
MD_EMPHASIS_RE = re.compile(r"\*\*[^*\n]+\*\*|(?<![\w`])`[^`\n]+`(?![\w`])")
IMG_SRC_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*([\"'])(.*?)\1", re.I)
TAG_NAME_RE = re.compile(r"</?\s*([A-Za-z][A-Za-z0-9-]*)[^<>]*?>")
CODE_BLOCK_RE = re.compile(r"<pre\b.*?</pre>|<code\b.*?</code>", re.I | re.S)
KNOWN_HTML = {
    "a", "b", "i", "u", "s", "em", "strong", "sub", "sup", "br", "hr", "p", "div", "span",
    "ol", "ul", "li", "dl", "dt", "dd", "code", "pre", "kbd", "samp", "var", "mark", "small",
    "blockquote", "img", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption",
    "h1", "h2", "h3", "h4", "h5", "h6", "details", "summary", "figure", "figcaption", "font",
}
BALANCED = ["ol", "ul", "li", "pre", "code", "table", "tr", "td", "th", "b", "i", "strong", "em", "div"]
LONG_BACK_CHARS = 1200
ANCHOR_RE = re.compile(r"<a\b", re.I)

CANDI_MODEL = "Candi"
CANDI_CSS = """\
.card { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; font-size: 20px;
  line-height: 1.5; text-align: left; color: #1d1d1f; background: #fdfdfd;
  max-width: 46em; margin: 0 auto; padding: 0 .6em; }
.card.nightMode, .night_mode .card { color: #e4e4e4; background: #1e1f22; }
code, pre { font-family: ui-monospace, "JetBrains Mono", "Fira Code", Menlo, monospace; font-size: .9em; }
code { background: rgba(127,127,127,.16); padding: .05em .3em; border-radius: 4px; }
pre { background: rgba(127,127,127,.12); padding: .6em .8em; border-radius: 6px; overflow-x: auto; }
pre code { background: none; padding: 0; }
ol, ul { padding-left: 1.4em; } li { margin: .2em 0; }
table { border-collapse: collapse; } td, th { border: 1px solid rgba(127,127,127,.4); padding: .2em .5em; }
img { max-width: 100%; height: auto; }
hr#answer { border: none; border-top: 1px solid rgba(127,127,127,.4); margin: .8em 0; }
.source { margin-top: 1.4em; font-size: .72em; opacity: .65; }
"""
CANDI_FRONT = "{{Front}}"
CANDI_BACK = ('{{FrontSide}}\n<hr id=answer>\n{{Back}}\n'
              '{{#Source}}<div class="source">{{Source}}</div>{{/Source}}')


class ToolError(Exception):
    """An error the agent should see and act on."""


# --------------------------------------------------------------------------- config


def env(name, default=None):
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def anki_base():
    base = env("CANDI_ANKI_BASE") or env("ANKI_BASE")
    if base:
        return os.path.expanduser(base)
    data = env("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    return os.path.join(data, "Anki2")


def tanki_config_path():
    path = env("CANDI_TANKI_CONFIG")
    if path:
        return os.path.expanduser(path)
    cfg = env("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    return os.path.join(cfg, "tanki", "config.toml")


def read_toml(path):
    try:
        import tomllib  # Python 3.11+
    except ImportError:  # pragma: no cover - older Pythons
        return None
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, ValueError):
        return None


def anki_profile():
    profile = env("CANDI_PROFILE")
    if profile:
        return profile
    cfg = read_toml(tanki_config_path()) or {}
    if cfg.get("last_profile"):
        return cfg["last_profile"]
    base = anki_base()
    try:
        found = [d for d in sorted(os.listdir(base))
                 if os.path.isfile(os.path.join(base, d, "collection.anki2"))]
    except OSError:
        found = []
    return found[0] if len(found) == 1 else None


def media_dir():
    profile = anki_profile()
    return os.path.join(anki_base(), profile, "collection.media") if profile else None


def tanki_global_args():
    args = []
    if env("CANDI_ANKI_BASE"):
        args += ["--base", anki_base()]
    if env("CANDI_PROFILE"):
        args += ["--profile", env("CANDI_PROFILE")]
    if env("CANDI_TANKI_CONFIG"):
        args += ["--config", tanki_config_path()]
    return args


def notetype():
    """(model, front field, back field, source field)."""
    name = env("CANDI_NOTETYPE", CANDI_MODEL)
    if name == CANDI_MODEL:
        return name, "Front", "Back", "Source"
    return (name, env("CANDI_FRONT_FIELD", "Front"), env("CANDI_BACK_FIELD", "Back"),
            env("CANDI_SOURCE_FIELD", "Source"))


def db_path():
    return os.path.expanduser(env("CANDI_DB", "~/.local/share/candi/candi.db"))


def profile_key():
    """Which collection the ledger rows belong to (note ids are per collection)."""
    return f"{os.path.abspath(anki_base())}|{anki_profile() or '-'}"


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "cards"


# --------------------------------------------------------------------------- cards


def parse_file(path):
    """Read a Front<TAB>Back<TAB>Tags[<TAB>Source] file. Returns (cards, errors)."""
    path = os.path.expanduser(path)
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        raise ToolError(f"cannot read {path}: {exc.strerror}")
    cards, errors = [], []
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.startswith("#"):
            continue  # blank lines and Anki header lines (#separator:tab, ...)
        fields = line.split("\t")
        if len(fields) not in (3, 4):
            errors.append({"card": f"line {number}", "error":
                           "needs 2 tabs (front, back, tags) or 3 (plus source); "
                           f"found {len(fields) - 1}"})
            continue
        cards.append({"front": fields[0], "back": fields[1], "tags": fields[2],
                      "source": fields[3] if len(fields) == 4 else "", "id": "",
                      "where": f"line {number}"})
    return cards, errors


def normalise(raw_cards):
    cards = []
    for i, card in enumerate(raw_cards, 1):
        if not isinstance(card, dict):
            raise ToolError("each card must be an object with front, back and tags")
        tags = card.get("tags", "")
        if isinstance(tags, list):
            tags = " ".join(str(t) for t in tags)
        cards.append({"front": str(card.get("front", "")), "back": str(card.get("back", "")),
                      "tags": str(tags), "source": str(card.get("source") or ""),
                      "id": str(card.get("id") or ""), "where": f"card {i}"})
    return cards


def visible_text(fragment):
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def check_cards(cards, extra_tags="", media_files=()):
    """Validate cards against the format and readability rules. Returns (errors, warnings)."""
    errors, warnings = [], []
    supplied = {os.path.basename(p) for p in media_files}
    mdir = media_dir()
    seen_fronts, seen_ids = {}, {}

    def err(card, msg):
        errors.append({"card": card["where"], "front": card["front"][:60], "error": msg})

    def warn(card, msg):
        warnings.append({"card": card["where"], "front": card["front"][:60], "warning": msg})

    for card in cards:
        for name in ("front", "back", "tags"):
            value = card[name]
            if not value.strip():
                err(card, f"{name} is empty")
            if "\t" in value:
                err(card, f"{name} contains a tab; tabs are only separators")
            if "\n" in value or "\r" in value:
                err(card, f"{name} contains a line break; keep one physical line and use <br>")
        for name in ("source", "id"):
            value = card.get(name, "")
            if "\t" in value or "\n" in value or "\r" in value:
                err(card, f"{name} must be one line without tabs")
        source = card.get("source", "")
        if WIKILINK_RE.search(source) or MD_LINK_RE.search(source) or ANCHOR_RE.search(source):
            err(card, "source must be a plain-text citation (title, section, page), not a link")
        if card.get("id"):
            if card["id"] in seen_ids:
                err(card, f"duplicate id {card['id']!r} (same as {seen_ids[card['id']]})")
            seen_ids.setdefault(card["id"], card["where"])
        tags = (card["tags"] + " " + extra_tags).split()
        bad = [t for t in tags if not TAG_RE.match(t)]
        if bad:
            err(card, f"tags must be lowercase slugs separated by spaces: {bad}")

        for name in ("front", "back"):
            text = card[name]
            if WIKILINK_RE.search(text):
                err(card, f"{name} has an Obsidian [[wikilink]]; cards must not contain links")
            if MD_LINK_RE.search(text):
                err(card, f"{name} has a Markdown link; cards must not contain links")
            outside_code = CODE_BLOCK_RE.sub("", text)
            if DOLLAR_MATH_RE.search(outside_code):
                err(card, f"{name} uses $...$ math; use \\( ... \\) inline and \\[ ... \\] display")
            if MD_EMPHASIS_RE.search(outside_code):
                warn(card, f"{name} has Markdown (**bold** or `code`), which Anki shows literally; "
                           "use <b> or <code>")
            for match in TAG_NAME_RE.finditer(outside_code):
                tag = match.group(1).lower()
                if tag not in KNOWN_HTML:
                    warn(card, f"{name} has <{match.group(1)}>, which is not HTML and will vanish in Anki; "
                               "escape it as &lt;...&gt;")
                    break
            lowered = text.lower()
            for tag in BALANCED:
                opened = len(re.findall(rf"<{tag}\b", lowered))
                closed = len(re.findall(rf"</{tag}\s*>", lowered))
                if opened != closed:
                    warn(card, f"{name} has {opened} <{tag}> but {closed} </{tag}>")
            for _, src in IMG_SRC_RE.findall(text):
                if "/" in src or "\\" in src or ":" in src:
                    err(card, f"image src {src!r} must be a bare filename stored in Anki's media folder")
                elif src not in supplied and not (mdir and os.path.isfile(os.path.join(mdir, src))):
                    err(card, f"image {src!r} is not in Anki's media folder; pass its path in media_files")

        if len(visible_text(card["back"])) > LONG_BACK_CHARS:
            warn(card, "back is very long; split it into focused cards or structure it with <ol>/<br>")
        key = visible_text(card["front"]).strip().lower()
        if key in seen_fronts:
            err(card, f"duplicate front (same as {seen_fronts[key]})")
        else:
            seen_fronts[key] = card["where"]
    return errors, warnings


def card_tags(card, extra_tags=""):
    return list(dict.fromkeys((card["tags"] + " " + extra_tags).split()))


def card_line(card, extra_tags=""):
    line = f"{card['front']}\t{card['back']}\t{' '.join(card_tags(card, extra_tags))}"
    return line + (f"\t{card['source']}" if card.get("source") else "")


def card_ident(card):
    """What identifies a card across saves: its id, else its front's visible text."""
    if card.get("id"):
        return "id:" + card["id"]
    return "front:" + " ".join(visible_text(card["front"]).lower().split())


# --------------------------------------------------------------------------- ledger

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    profile    TEXT NOT NULL,
    key        TEXT NOT NULL,
    scope      TEXT NOT NULL,
    note_id    INTEGER NOT NULL,
    deck       TEXT NOT NULL,
    front      TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (profile, key)
);
CREATE INDEX IF NOT EXISTS notes_scope ON notes (profile, scope);
CREATE TABLE IF NOT EXISTS batches (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    profile    TEXT NOT NULL,
    deck       TEXT NOT NULL,
    scope      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    undone_at  TEXT
);
CREATE TABLE IF NOT EXISTS batch_notes (
    batch_id INTEGER NOT NULL REFERENCES batches (id),
    note_id  INTEGER NOT NULL,
    key      TEXT NOT NULL,
    action   TEXT NOT NULL CHECK (action IN ('added', 'updated', 'deleted')),
    before   TEXT
);
CREATE INDEX IF NOT EXISTS batch_notes_note ON batch_notes (note_id);
"""


def now():
    return datetime.now().isoformat(timespec="seconds")


def ledger():
    path = db_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db


def scope_of(args, deck):
    """Cards from one file form one scope; inline cards are scoped by their deck."""
    if args.get("file"):
        return "file:" + os.path.abspath(os.path.expanduser(args["file"]))
    return "deck:" + deck


class Batch:
    """Collects what one save did, so undo_import can reverse it."""

    def __init__(self, db, deck, scope):
        self.db, self.deck, self.scope, self.id = db, deck, scope, None

    def log(self, note_id, key, action, before=None):
        if self.id is None:
            self.id = self.db.execute(
                "INSERT INTO batches (profile, deck, scope, created_at) VALUES (?, ?, ?, ?)",
                (profile_key(), self.deck, self.scope, now())).lastrowid
        self.db.execute("INSERT INTO batch_notes (batch_id, note_id, key, action, before) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (self.id, note_id, key, action, json.dumps(before) if before else None))


def remember(db, key, scope, note_id, deck, front):
    db.execute("INSERT OR REPLACE INTO notes (profile, key, scope, note_id, deck, front, updated_at) "
               "VALUES (?, ?, ?, ?, ?, ?, ?)",
               (profile_key(), key, scope, note_id, deck, visible_text(front)[:200], now()))


def forget(db, key):
    db.execute("DELETE FROM notes WHERE profile = ? AND key = ?", (profile_key(), key))


# --------------------------------------------------------------------------- Anki access


class Anki:
    """An AnkiConnect session. Uses the API already answering, else starts a private
    `tanki serve` for the duration of the `with` block (that needs the collection closed)."""

    LOCKED = {20: "the collection is open in Anki desktop or tanki",
              25: "collection.anki2-wal exists: Anki desktop is running or crashed"}

    def __init__(self):
        self.url = env("CANDI_ANKICONNECT_URL", "http://127.0.0.1:8765")
        self.key = env("CANDI_ANKICONNECT_KEY")
        self.tanki = env("CANDI_TANKI", "tanki")
        self.proc = None
        self.via = None

    def call(self, action, timeout=30, **params):
        body = {"action": action, "version": 6, "params": params}
        if self.key and not self.proc:
            body["key"] = self.key
        req = urllib.request.Request(self.url, json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            reply = json.loads(resp.read().decode())
        if reply.get("error"):
            raise ToolError(f"AnkiConnect {action}: {reply['error']}")
        return reply.get("result")

    def reachable(self):
        try:
            return self.call("version", timeout=2) is not None
        except (OSError, urllib.error.URLError, ValueError, ToolError):
            return False

    def tanki_found(self):
        return shutil.which(self.tanki) is not None

    def __enter__(self):
        choice = env("CANDI_BACKEND", "auto")
        if choice != "tanki" and self.reachable():
            self.via = "ankiconnect"
            return self
        if choice == "ankiconnect":
            raise ToolError(f"AnkiConnect is not answering at {self.url}")
        if not self.tanki_found():
            raise ToolError("no way to reach Anki: start tanki (or Anki desktop with AnkiConnect), "
                            f"or install tanki (binary {self.tanki!r} not found)")
        self.start_serve()
        self.via = "tanki serve"
        return self

    def start_serve(self):
        self.proc = subprocess.Popen(
            [self.tanki, *tanki_global_args(), "--json", "serve", "--bind", "127.0.0.1:0"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        first = self.proc.stdout.readline()  # {"address": ...} once listening; empty if it exited
        try:
            address = json.loads(first)["address"]
        except (ValueError, KeyError, TypeError):
            code = self.proc.wait(timeout=10)
            err = self.proc.stderr.read().strip()
            self.close_pipes()
            self.proc = None
            if code in self.LOCKED:
                raise ToolError(
                    f"cannot reach Anki: {self.LOCKED[code]}, and no AnkiConnect API is answering. "
                    "Close Anki/tanki and retry, or let tanki serve while its TUI runs: set "
                    "[connect] in_tui = true in tanki's config.toml")
            raise ToolError(f"tanki serve failed (exit {code}): {err[:400]}")
        self.url = f"http://{address}"

    def __exit__(self, *exc):
        if self.proc:
            self.proc.terminate()  # tanki closes the collection cleanly on SIGTERM
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.close_pipes()
            self.proc = None
        return False

    def close_pipes(self):
        for pipe in (self.proc.stdout, self.proc.stderr):
            if pipe:
                pipe.close()

    # -- helpers over the API

    def ensure_model(self):
        model, front, back, source = notetype()
        if model not in self.call("modelNames"):
            if model != CANDI_MODEL:
                raise ToolError(f"note type {model!r} does not exist in Anki")
            self.call("createModel", modelName=CANDI_MODEL, inOrderFields=["Front", "Back", "Source"],
                      css=CANDI_CSS, isCloze=False,
                      cardTemplates=[{"Name": "Card 1", "Front": CANDI_FRONT, "Back": CANDI_BACK}])
        names = self.call("modelFieldNames", modelName=model)
        missing = [f for f in (front, back) if f not in names]
        if missing:
            raise ToolError(f"note type {model!r} has no field(s) {missing}; set CANDI_FRONT_FIELD/"
                            "CANDI_BACK_FIELD")
        return model, front, back, source if source in names else None

    def notes_info(self, ids):
        if not ids:
            return {}
        infos = self.call("notesInfo", notes=list(ids))
        return {i: info for i, info in zip(ids, infos) if info and info.get("noteId")}

    def store_media(self, media_files):
        mdir = media_dir()
        for path in media_files:
            name = os.path.basename(path)
            target = os.path.join(mdir, name) if mdir else None
            if target and os.path.exists(target) and not same_file_content(path, target):
                raise ToolError(f"a different file named {name!r} is already in Anki's media folder; "
                                "rename the image")
            self.call("storeMediaFile", filename=name, path=os.path.abspath(path))


def same_file_content(a, b):
    with open(a, "rb") as fa, open(b, "rb") as fb:
        return fa.read() == fb.read()


def note_fields(card, front, back, source):
    fields = {front: card["front"], back: card["back"]}
    if source:
        fields[source] = card.get("source", "")
    elif card.get("source"):
        fields[back] += f'<br><br><small>Source: {card["source"]}</small>'
    return fields


def snapshot(info, deck):
    return {"fields": {k: v["value"] for k, v in info["fields"].items()}, "tags": info["tags"],
            "deck": deck, "model": info.get("modelName")}


def sync_cards(anki, db, cards, deck, scope, extra, prune):
    """Add new cards, update changed ones, and (with prune) delete ones removed from the scope."""
    model, front, back, source = anki.ensure_model()
    anki.call("createDeck", deck=deck)
    batch = Batch(db, deck, scope)
    profile = profile_key()
    keys = [scope + "\x1f" + card_ident(c) for c in cards]
    known = {r["key"]: r for r in db.execute(
        "SELECT * FROM notes WHERE profile = ? AND scope = ?", (profile, scope))}
    infos = anki.notes_info([known[k]["note_id"] for k in keys if k in known])
    result = {"added": 0, "updated": 0, "unchanged": 0, "skipped": [], "removed": 0, "stale": []}

    fresh = []
    for card, key in zip(cards, keys):
        row = known.get(key)
        info = infos.get(row["note_id"]) if row else None
        if not info:
            fresh.append((card, key))
            continue
        want = note_fields(card, front, back, source)
        have = {k: v["value"] for k, v in info["fields"].items()}
        tags = card_tags(card, extra)
        fields_differ = any(have.get(k) != v for k, v in want.items() if k in have)
        tags_differ = sorted(tags) != sorted(info["tags"])
        moved = row["deck"] != deck
        if not (fields_differ or tags_differ or moved):
            result["unchanged"] += 1
            continue
        batch.log(info["noteId"], key, "updated", snapshot(info, row["deck"]))
        if fields_differ or tags_differ:
            anki.call("updateNote", note={"id": info["noteId"],
                                          "fields": {k: v for k, v in want.items() if k in have},
                                          "tags": tags})
        if moved and info.get("cards"):
            anki.call("changeDeck", cards=info["cards"], deck=deck)
        remember(db, key, scope, info["noteId"], deck, card["front"])
        result["updated"] += 1

    if fresh:
        notes = [{"deckName": deck, "modelName": model,
                  "fields": note_fields(c, front, back, source), "tags": card_tags(c, extra),
                  "options": {"allowDuplicate": False}} for c, _ in fresh]
        checks = anki.call("canAddNotesWithErrorDetail", notes=notes)
        addable = []
        for (card, key), note, ok in zip(fresh, notes, checks):
            if ok.get("canAdd"):
                addable.append((card, key, note))
            else:
                reason = ok.get("error") or "cannot add"
                if "duplicate" in reason.lower():
                    reason = "duplicate: a note with this front already exists (not made by candi here)"
                result["skipped"].append({"front": visible_text(card["front"])[:60], "reason": reason})
        ids = anki.call("addNotes", notes=[n for _, _, n in addable]) if addable else []
        for (card, key, _), note_id in zip(addable, ids):
            if not note_id:
                result["skipped"].append({"front": visible_text(card["front"])[:60], "reason": "rejected"})
                continue
            batch.log(note_id, key, "added")
            remember(db, key, scope, note_id, deck, card["front"])
            result["added"] += 1

    if scope.startswith("file:"):
        gone = [r for k, r in known.items() if k not in set(keys)]
        if gone and prune:
            gone_infos = anki.notes_info([r["note_id"] for r in gone])
            doomed = []
            for r in gone:
                info = gone_infos.get(r["note_id"])
                if info:
                    batch.log(r["note_id"], r["key"], "deleted", snapshot(info, r["deck"]))
                    doomed.append(r["note_id"])
                forget(db, r["key"])
            if doomed:
                anki.call("deleteNotes", notes=doomed)
            result["removed"] = len(doomed)
        else:
            result["stale"] = [r["front"][:60] for r in gone]
    result["batch"] = batch.id
    return result


# --------------------------------------------------------------------------- terminal


def launch_in_new_tab(command, label="tanki"):
    """Open a new terminal tab running `command` (a list). Returns a description."""
    cmd = shlex.join(command)
    template = env("CANDI_TERMINAL_CMD")
    if template:
        subprocess.Popen(shlex.split(template.replace("{cmd}", shlex.quote(cmd))),
                         start_new_session=True)
        return f"CANDI_TERMINAL_CMD: {template}"
    herdr = env("HERDR_BIN_PATH") or shutil.which("herdr")
    if env("HERDR_ENV") and herdr:
        args = [herdr, "tab", "create", "--label", label, "--cwd", os.path.expanduser("~"), "--focus"]
        if env("HERDR_WORKSPACE_ID"):
            args += ["--workspace", env("HERDR_WORKSPACE_ID")]
        created = subprocess.run(args, capture_output=True, text=True, timeout=20)
        if created.returncode != 0:
            raise ToolError(f"herdr tab create failed: {created.stderr.strip()[:300]}")
        pane = json.loads(created.stdout)["result"]["root_pane"]["pane_id"]
        ran = subprocess.run([herdr, "pane", "run", pane, cmd], capture_output=True, text=True, timeout=20)
        if ran.returncode != 0:
            raise ToolError(f"herdr pane run failed: {ran.stderr.strip()[:300]}")
        return f"herdr tab (pane {pane})"
    if env("TMUX") and shutil.which("tmux"):
        subprocess.run(["tmux", "new-window", "-n", label, cmd], check=True, timeout=20)
        return "tmux window"
    if env("ZELLIJ") and shutil.which("zellij"):
        subprocess.run(["zellij", "action", "new-tab", "--name", label], check=True, timeout=20)
        subprocess.run(["zellij", "run", "--close-on-exit", "--", *command], check=True, timeout=20)
        return "zellij tab"
    if env("KITTY_WINDOW_ID") and shutil.which("kitty"):
        subprocess.run(["kitty", "@", "launch", "--type=tab", "--tab-title", label, *command],
                       check=True, timeout=20)
        return "kitty tab"
    if env("WEZTERM_PANE") and shutil.which("wezterm"):
        subprocess.run(["wezterm", "cli", "spawn", "--", *command], check=True, timeout=20)
        return "wezterm tab"
    for term, prefix in (("ghostty", ["-e"]), ("gnome-terminal", ["--tab", "--"]), ("kitty", []),
                         ("x-terminal-emulator", ["-e"])):
        if shutil.which(term):
            subprocess.Popen([term, *prefix, *command], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"new {term} window"
    raise ToolError("no supported terminal found; set CANDI_TERMINAL_CMD, e.g. 'foot -e {cmd}'")


# --------------------------------------------------------------------------- tools


def resolve_cards(args):
    file, raw = args.get("file"), args.get("cards")
    if bool(file) == bool(raw):
        raise ToolError("give exactly one of 'cards' (a list) or 'file' (a Front<TAB>Back<TAB>Tags .txt)")
    if file:
        return parse_file(file)
    if not isinstance(raw, list):
        raise ToolError("'cards' must be an array")
    return normalise(raw), []


def derive_deck(file, root, prefix=None):
    """Anki deck from a cards file's folder relative to a root, e.g. A/B/cards.txt -> A::B."""
    folder = os.path.dirname(os.path.abspath(os.path.expanduser(file)))
    rel = os.path.relpath(folder, os.path.abspath(os.path.expanduser(root)))
    if rel.startswith(".."):
        raise ToolError(f"{file} is not inside {root}")
    parts = [] if rel == "." else rel.split(os.sep)
    if prefix:
        parts = [p for p in prefix.split("::") if p] + parts
    if not parts:
        raise ToolError("cannot derive a deck: the file is at the root and no deck_prefix was given")
    return "::".join(parts)


def tool_validate_cards(args):
    cards, errors = resolve_cards(args)
    media_files = args.get("media_files") or []
    more_errors, warnings = check_cards(cards, args.get("extra_tags", ""), media_files)
    errors += more_errors
    return {"cards": len(cards), "valid": not errors, "errors": errors, "warnings": warnings}


def tool_save_cards(args):
    cards, errors = resolve_cards(args)
    if not cards and not errors:
        raise ToolError("no cards to save")
    extra = args.get("extra_tags", "") or ""
    media_files = [os.path.expanduser(p) for p in (args.get("media_files") or [])]
    for path in media_files:
        if not os.path.isfile(path):
            raise ToolError(f"media file not found: {path}")
    more_errors, warnings = check_cards(cards, extra, media_files)
    errors += more_errors
    if errors:
        return {"saved": False, "errors": errors, "warnings": warnings,
                "hint": "fix the errors and call save_cards again; nothing was imported"}

    deck = args.get("deck")
    if not deck:
        if args.get("file") and args.get("vault_root"):
            deck = derive_deck(args["file"], args["vault_root"], args.get("deck_prefix"))
        else:
            raise ToolError("give 'deck', or 'file' with 'vault_root' to derive it from the folder")
    scope = scope_of(args, deck)

    record = None
    if args.get("cards"):
        record = os.path.expanduser(args.get("record_file") or os.path.join(
            env("CANDI_RECORDS_DIR", os.path.expanduser("~/.local/share/candi/records")),
            f"{slug(deck)}.txt"))

    db = ledger()
    try:
        if args.get("dry_run"):
            known = {r["key"] for r in db.execute(
                "SELECT key FROM notes WHERE profile = ? AND scope = ?", (profile_key(), scope))}
            seen = sum(1 for c in cards if scope + "\x1f" + card_ident(c) in known)
            return {"saved": False, "dry_run": True, "deck": deck, "cards": len(cards),
                    "new": len(cards) - seen, "already_saved": seen, "warnings": warnings,
                    "record_file": record}
        with Anki() as anki:
            try:
                anki.store_media(media_files)
                result = sync_cards(anki, db, cards, deck, scope, extra, bool(args.get("prune")))
            finally:
                db.commit()  # keep the ledger true to whatever reached Anki, even on failure
        result["via"] = anki.via
    finally:
        db.close()

    if record and (result["added"] or result["updated"]):
        os.makedirs(os.path.dirname(record) or ".", exist_ok=True)
        with open(record, "a", encoding="utf-8") as fh:
            fh.write(f"# {now()} deck: {deck}\n")
            fh.write("\n".join(card_line(c, extra) for c in cards) + "\n")
    else:
        record = None
    if result["stale"]:
        result["hint"] = ("'stale' cards were saved from this file before but are no longer in it; "
                          "save again with prune=true to delete them from Anki")
    if result["batch"]:
        result["undo"] = f"undo_import(batch={result['batch']}) reverses this save"
    result.update({"saved": True, "deck": deck, "cards": len(cards), "warnings": warnings,
                   "record_file": record})
    return result


def live_batch(db, batch_id=None):
    profile = profile_key()
    if batch_id is None:
        row = db.execute("SELECT * FROM batches WHERE profile = ? AND undone_at IS NULL "
                         "ORDER BY id DESC LIMIT 1", (profile,)).fetchone()
        if not row:
            raise ToolError("there is no import to undo")
        return row
    row = db.execute("SELECT * FROM batches WHERE id = ? AND profile = ?", (batch_id, profile)).fetchone()
    if not row:
        raise ToolError(f"no batch {batch_id} for this Anki profile; see list_imports")
    if row["undone_at"]:
        raise ToolError(f"batch {batch_id} was already undone at {row['undone_at']}")
    return row


def tool_undo_import(args):
    db = ledger()
    try:
        batch = live_batch(db, args.get("batch"))
        rows = db.execute("SELECT * FROM batch_notes WHERE batch_id = ?", (batch["id"],)).fetchall()
        later = db.execute(
            "SELECT DISTINCT b.id FROM batches b JOIN batch_notes n ON n.batch_id = b.id "
            "WHERE b.profile = ? AND b.id > ? AND b.undone_at IS NULL AND n.key IN "
            "(SELECT key FROM batch_notes WHERE batch_id = ?)",
            (batch["profile"], batch["id"], batch["id"])).fetchall()
        if later:
            raise ToolError(f"later imports {[r['id'] for r in later]} changed the same cards; "
                            "undo those first")
        out = {"batch": batch["id"], "deck": batch["deck"], "deleted": 0, "restored": 0,
               "readded": 0, "already_gone": 0}
        with Anki() as anki:
            try:
                model, front, back, _ = anki.ensure_model()
                infos = anki.notes_info([r["note_id"] for r in rows if r["action"] != "deleted"])
                added = [r for r in rows if r["action"] == "added"]
                present = [r["note_id"] for r in added if r["note_id"] in infos]
                if present:
                    anki.call("deleteNotes", notes=present)
                for r in added:
                    forget(db, r["key"])
                out["deleted"] = len(present)
                out["already_gone"] = len(added) - len(present)
                for r in rows:
                    before = json.loads(r["before"]) if r["before"] else None
                    if r["action"] == "updated":
                        info = infos.get(r["note_id"])
                        if not info:
                            out["already_gone"] += 1
                            forget(db, r["key"])
                            continue
                        fields = {k: v for k, v in before["fields"].items() if k in info["fields"]}
                        anki.call("updateNote", note={"id": r["note_id"], "fields": fields,
                                                      "tags": before["tags"]})
                        if before["deck"] != batch["deck"] and info.get("cards"):
                            anki.call("changeDeck", cards=info["cards"], deck=before["deck"])
                        remember(db, r["key"], batch["scope"], r["note_id"], before["deck"],
                                 before["fields"].get(front, ""))
                        out["restored"] += 1
                    elif r["action"] == "deleted":
                        anki.call("createDeck", deck=before["deck"])
                        ids = anki.call("addNotes", notes=[{
                            "deckName": before["deck"], "modelName": before.get("model") or model,
                            "fields": before["fields"], "tags": before["tags"],
                            "options": {"allowDuplicate": True}}])
                        if ids and ids[0]:
                            remember(db, r["key"], batch["scope"], ids[0], before["deck"],
                                     before["fields"].get(front, ""))
                            out["readded"] += 1
                db.execute("UPDATE batches SET undone_at = ? WHERE id = ?", (now(), batch["id"]))
            finally:
                db.commit()
        if out["readded"]:
            out["note"] = "re-added cards start as new: their review history was deleted with them"
        out["via"] = anki.via
        return out
    finally:
        db.close()


def tool_list_imports(args):
    limit = max(1, min(int(args.get("limit") or 10), 100))
    db = ledger()
    try:
        rows = db.execute(
            "SELECT b.*, SUM(n.action = 'added') AS added, SUM(n.action = 'updated') AS updated, "
            "SUM(n.action = 'deleted') AS deleted FROM batches b "
            "LEFT JOIN batch_notes n ON n.batch_id = b.id WHERE b.profile = ? "
            "GROUP BY b.id ORDER BY b.id DESC LIMIT ?", (profile_key(), limit)).fetchall()
        total = db.execute("SELECT COUNT(*) FROM notes WHERE profile = ?", (profile_key(),)).fetchone()[0]
    finally:
        db.close()
    return {"cards_tracked": total, "imports": [
        {"batch": r["id"], "at": r["created_at"], "deck": r["deck"],
         "from": r["scope"].split(":", 1)[1] if r["scope"].startswith("file:") else "inline",
         "added": r["added"] or 0, "updated": r["updated"] or 0, "deleted": r["deleted"] or 0,
         "undone_at": r["undone_at"]} for r in rows]}


def tool_open_tanki(args):
    binary = env("CANDI_TANKI", "tanki")
    if not shutil.which(binary):
        raise ToolError(f"tanki binary {binary!r} not found")
    deck = args.get("deck")
    command = [shutil.which(binary), *tanki_global_args()]
    if deck:
        command += ["review", deck]
    where = launch_in_new_tab(command)
    out = {"opened": where, "command": shlex.join(command)}
    cfg = read_toml(tanki_config_path()) or {}
    if not (cfg.get("connect") or {}).get("in_tui"):
        out["note"] = ("tanki now holds the collection, so saving cards fails until it closes. To save "
                       "while it is open, set [connect] in_tui = true in tanki's config.toml")
    return out


def tool_anki_status(args):
    anki = Anki()
    model, front, back, source = notetype()
    status = {"ankiconnect": {"url": anki.url, "reachable": anki.reachable()},
              "tanki": {"binary": anki.tanki, "found": anki.tanki_found()},
              "anki_base": anki_base(), "profile": anki_profile(), "media_dir": media_dir(),
              "notetype": {"name": model, "front": front, "back": back, "source": source},
              "ledger": db_path()}
    try:
        with anki:
            status["save_via"] = anki.via
            status["decks"] = sorted(anki.call("deckNames"))
            status["notetype"]["exists"] = model in anki.call("modelNames")
    except ToolError as exc:
        status["save_via"] = None
        status["problem"] = str(exc)
    return status


CARD_ITEM = {
    "type": "object",
    "properties": {
        "front": {"type": "string"},
        "back": {"type": "string", "description": "One physical line; HTML allowed (<br>, <ol><li>, <code>)."},
        "tags": {"type": "string", "description": "Lowercase slugs separated by spaces."},
        "source": {"type": "string", "description": "Plain-text citation shown under the answer, "
                                                    "e.g. 'The Rust Book, ch. 4.1'. No links."},
        "id": {"type": "string", "description": "Stable id for this card within the deck (e.g. 'kp-12'). "
                                                "Saving a card with the same id updates it, even if "
                                                "its front changed. Default: the front's text."},
    },
    "required": ["front", "back", "tags"],
    "additionalProperties": False,
}
SOURCE_PROPS = {
    "cards": {"type": "array", "items": CARD_ITEM},
    "file": {"type": "string", "description": "A Front<TAB>Back<TAB>Tags[<TAB>Source] .txt file "
                                             "instead of 'cards'."},
    "extra_tags": {"type": "string", "description": "Tags added to every card."},
    "media_files": {"type": "array", "items": {"type": "string"},
                    "description": "Absolute paths of images the cards reference by bare filename."},
}

TOOLS = [
    ("validate_cards", tool_validate_cards,
     "Check flashcards against the format and readability rules without importing. Give 'cards' or "
     "'file'. Returns errors (must fix) and warnings (should fix).",
     {"type": "object", "properties": SOURCE_PROPS, "additionalProperties": False}),
    ("save_cards", tool_save_cards,
     "Validate flashcards and save them into Anki: new cards are added, cards saved before (same id, "
     "or same front, from the same file or into the same deck) are updated in place, keeping their "
     "review history. Imports nothing if any card has an error. Fronts that already exist in notes "
     "candi did not make are skipped. Each save is a batch that undo_import reverses. Inline cards "
     "are also appended to a .txt record.",
     {"type": "object", "properties": {
         **SOURCE_PROPS,
         "deck": {"type": "string", "description": "Target deck, e.g. 'Tutor::Rust ownership'. Created if missing."},
         "vault_root": {"type": "string", "description": "With 'file' and no 'deck': derive the deck "
                                                         "from the file's folder relative to this root."},
         "deck_prefix": {"type": "string", "description": "Parent deck prepended to a derived deck."},
         "prune": {"type": "boolean", "description": "With 'file': delete cards saved from this file "
                                                     "before that are no longer in it (reported as "
                                                     "'stale' otherwise)."},
         "record_file": {"type": "string", "description": "Where to append inline cards as .txt."},
         "dry_run": {"type": "boolean", "description": "Validate and count new vs already-saved cards; "
                                                       "touch nothing."},
     }, "additionalProperties": False}),
    ("undo_import", tool_undo_import,
     "Reverse a save_cards batch: delete the cards it added, restore the cards it updated, and re-add "
     "the cards it pruned. Default: the most recent batch. Use when the user wants the last cards gone.",
     {"type": "object", "properties": {"batch": {"type": "integer", "description": "Batch id from "
                                                 "save_cards or list_imports."}},
      "additionalProperties": False}),
    ("list_imports", tool_list_imports,
     "Recent save_cards batches (newest first) with what each added, updated or deleted.",
     {"type": "object", "properties": {"limit": {"type": "integer"}}, "additionalProperties": False}),
    ("open_tanki", tool_open_tanki,
     "Open tanki in a new terminal tab (herdr, tmux, zellij, kitty, wezterm, or a new window), "
     "reviewing 'deck' if given. Only when the user asks to open tanki.",
     {"type": "object", "properties": {"deck": {"type": "string"}}, "additionalProperties": False}),
    ("anki_status", tool_anki_status,
     "How cards would be saved right now (a running AnkiConnect API, or a private tanki serve), "
     "the profile, note type, media folder and decks.",
     {"type": "object", "properties": {}, "additionalProperties": False}),
]
TOOL_INDEX = {name: fn for name, fn, _, _ in TOOLS}

INSTRUCTIONS = (
    "Flashcards for Anki/tanki. Write cards following the candi flashcards skill, then call save_cards "
    "(it validates and imports in one step). Call open_tanki only when the user asks to open tanki."
)


# --------------------------------------------------------------------------- MCP


def call_tool(name, arguments):
    fn = TOOL_INDEX.get(name)
    if fn is None:
        return {"content": [{"type": "text", "text": f"unknown tool {name!r}"}], "isError": True}
    try:
        result = fn(arguments or {})
    except ToolError as exc:
        return {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
    except Exception as exc:  # keep the server alive; report the fault
        return {"content": [{"type": "text", "text": f"Internal error: {type(exc).__name__}: {exc}"}],
                "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=1)}]}


def handle(msg):
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    method, msg_id, is_request = msg.get("method"), msg.get("id"), "id" in msg
    params = msg.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
                  "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                  "instructions": INSTRUCTIONS}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, _, d, s in TOOLS]}
    elif method == "tools/call":
        result = call_tool(params.get("name"), params.get("arguments"))
    elif not is_request:
        return None
    else:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": msg_id, "result": result} if is_request else None


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if isinstance(msg, list):
                reply = [r for r in (handle(m) for m in msg) if r is not None] or None
            else:
                reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
