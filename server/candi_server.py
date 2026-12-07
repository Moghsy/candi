#!/usr/bin/env python3
"""candi: validate flashcards and save them to Anki (tanki), served over stdio MCP.

Standard library only. Saving uses AnkiConnect when it answers (Anki desktop with the
add-on, `tanki serve`, or tanki's TUI with [connect] in_tui = true); otherwise it runs
`tanki import`, which needs the collection to be closed.

Environment (all optional):
  CANDI_ANKICONNECT_URL   default http://127.0.0.1:8765
  CANDI_ANKICONNECT_KEY   AnkiConnect api key, if one is set
  CANDI_BACKEND           auto (default) | ankiconnect | tanki
  CANDI_TANKI             tanki binary, default "tanki"
  CANDI_ANKI_BASE         Anki base folder (else ANKI_BASE, XDG_DATA_HOME/Anki2, ~/.local/share/Anki2)
  CANDI_PROFILE           Anki profile name (else tanki's last profile, else the only one)
  CANDI_TANKI_CONFIG      tanki config (else XDG_CONFIG_HOME/tanki/config.toml)
  CANDI_NOTETYPE          default Basic; CANDI_FRONT_FIELD / CANDI_BACK_FIELD default Front / Back
  CANDI_RECORDS_DIR       where saved batches are kept, default ~/.local/share/candi/records
  CANDI_TERMINAL_CMD      launcher template for open_tanki, e.g. "foot -e {cmd}"
"""

import html
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime

SERVER_NAME = "candi"
SERVER_VERSION = "0.1.0"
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
    return (env("CANDI_NOTETYPE", "Basic"), env("CANDI_FRONT_FIELD", "Front"),
            env("CANDI_BACK_FIELD", "Back"))


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "cards"


# --------------------------------------------------------------------------- cards


def parse_file(path):
    """Read a Front<TAB>Back<TAB>Tags file. Returns (cards, errors)."""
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
        if len(fields) != 3:
            errors.append({"card": f"line {number}", "error":
                           f"needs exactly 2 tabs (3 fields: front, back, tags); found {len(fields) - 1}"})
            continue
        cards.append({"front": fields[0], "back": fields[1], "tags": fields[2], "where": f"line {number}"})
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
                      "tags": str(tags), "where": f"card {i}"})
    return cards


def visible_text(fragment):
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def check_cards(cards, extra_tags="", media_files=()):
    """Validate cards against the format and readability rules. Returns (errors, warnings)."""
    errors, warnings = [], []
    supplied = {os.path.basename(p) for p in media_files}
    mdir = media_dir()
    seen_fronts = {}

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


def card_line(card, extra_tags=""):
    tags = " ".join(dict.fromkeys((card["tags"] + " " + extra_tags).split()))
    return f"{card['front']}\t{card['back']}\t{tags}"


# --------------------------------------------------------------------------- backends


class AnkiConnect:
    def __init__(self):
        self.url = env("CANDI_ANKICONNECT_URL", "http://127.0.0.1:8765")
        self.key = env("CANDI_ANKICONNECT_KEY")

    def call(self, action, timeout=10, **params):
        body = {"action": action, "version": 6, "params": params}
        if self.key:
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

    def save(self, deck, cards, extra_tags, media_files):
        model, front, back = notetype()
        for path in media_files:
            self.call("storeMediaFile", filename=os.path.basename(path), path=os.path.abspath(path))
        self.call("createDeck", deck=deck)
        notes = [{"deckName": deck, "modelName": model,
                  "fields": {front: c["front"], back: c["back"]},
                  "tags": list(dict.fromkeys((c["tags"] + " " + extra_tags).split())),
                  "options": {"allowDuplicate": False}} for c in cards]
        checks = self.call("canAddNotesWithErrorDetail", notes=notes)
        addable = [n for n, ok in zip(notes, checks) if ok.get("canAdd")]
        skipped = [{"front": n["fields"][front][:60], "reason": ok.get("error", "cannot add")}
                   for n, ok in zip(notes, checks) if not ok.get("canAdd")]
        ids = self.call("addNotes", notes=addable) if addable else []
        added = sum(1 for i in ids if i)
        return {"backend": "ankiconnect", "added": added,
                "skipped": skipped + [{"front": n["fields"][front][:60], "reason": "rejected"}
                                      for n, i in zip(addable, ids) if not i]}


class TankiCLI:
    LOCKED = {20: "the collection is open in Anki desktop or tanki",
              25: "collection.anki2-wal exists: Anki desktop is running or crashed"}

    def __init__(self):
        self.binary = env("CANDI_TANKI", "tanki")

    def available(self):
        return shutil.which(self.binary) is not None

    def run(self, *args):
        return subprocess.run([self.binary, *tanki_global_args(), *args],
                              capture_output=True, text=True, timeout=120)

    def save(self, deck, cards, extra_tags, media_files):
        mdir = media_dir()
        if media_files:
            if not mdir:
                raise ToolError("cannot find the Anki profile's media folder; set CANDI_PROFILE")
            os.makedirs(mdir, exist_ok=True)
            for path in media_files:
                target = os.path.join(mdir, os.path.basename(path))
                if os.path.exists(target) and not same_file_content(path, target):
                    raise ToolError(f"a different file named {os.path.basename(path)!r} is already in "
                                    "Anki's media folder; rename the image")
                shutil.copyfile(path, target)
        model, front, back = notetype()
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
            fh.write("#separator:tab\n#html:true\n")
            fh.write("\n".join(card_line(c, extra_tags) for c in cards) + "\n")
            tmp = fh.name
        try:
            proc = self.run("--json", "import", tmp, "--deck", deck, "--notetype", model,
                            "--map", f"{front}=1,{back}=2", "--tags-column", "3", "--dupes", "keep")
        finally:
            os.unlink(tmp)
        if proc.returncode in self.LOCKED:
            raise ToolError(
                f"tanki cannot import: {self.LOCKED[proc.returncode]}, and AnkiConnect is not answering. "
                "Close Anki/tanki and retry, or let tanki serve while its TUI runs: set "
                "[connect] in_tui = true in tanki's config.toml")
        if proc.returncode != 0:
            raise ToolError(f"tanki import failed (exit {proc.returncode}): "
                            f"{(proc.stderr or proc.stdout).strip()[:500]}")
        log = json.loads(proc.stdout).get("log", {})
        reasons = {"first_field_match": "duplicate: a note with this front already exists",
                   "duplicate": "duplicate of an existing note",
                   "conflicting": "conflicts with an existing note",
                   "missing_notetype": "note type missing", "missing_deck": "deck missing",
                   "empty_first_field": "empty front"}
        skipped = []
        for key, rows in (log.get("entries") or {}).items():
            if key in ("new", "updated") or not isinstance(rows, list):
                continue
            for row in rows:
                front = row[0] if isinstance(row, list) and row else str(row)
                skipped.append({"front": visible_text(str(front))[:60], "reason": reasons.get(key, key)})
        return {"backend": "tanki", "added": log.get("new", 0), "skipped": skipped}


def same_file_content(a, b):
    with open(a, "rb") as fa, open(b, "rb") as fb:
        return fa.read() == fb.read()


def pick_backend():
    choice = env("CANDI_BACKEND", "auto")
    ac, cli = AnkiConnect(), TankiCLI()
    if choice == "ankiconnect":
        if not ac.reachable():
            raise ToolError(f"AnkiConnect is not answering at {ac.url}")
        return ac
    if choice == "tanki":
        if not cli.available():
            raise ToolError(f"tanki binary {cli.binary!r} not found")
        return cli
    if ac.reachable():
        return ac
    if cli.available():
        return cli
    raise ToolError("no way to reach Anki: start tanki (or Anki desktop with AnkiConnect), or install tanki")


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

    record = None
    if args.get("cards"):
        record = os.path.expanduser(args.get("record_file") or os.path.join(
            env("CANDI_RECORDS_DIR", os.path.expanduser("~/.local/share/candi/records")),
            f"{slug(deck)}.txt"))

    if args.get("dry_run"):
        return {"saved": False, "dry_run": True, "deck": deck, "cards": len(cards),
                "warnings": warnings, "record_file": record}

    backend = pick_backend()
    result = backend.save(deck, cards, extra, media_files)
    if record:
        os.makedirs(os.path.dirname(record) or ".", exist_ok=True)
        with open(record, "a", encoding="utf-8") as fh:
            fh.write(f"# {datetime.now().isoformat(timespec='seconds')} deck: {deck}\n")
            fh.write("\n".join(card_line(c, extra) for c in cards) + "\n")
    result.update({"saved": True, "deck": deck, "cards": len(cards), "warnings": warnings,
                   "record_file": record})
    return result


def tool_open_tanki(args):
    cli = TankiCLI()
    if not cli.available():
        raise ToolError(f"tanki binary {cli.binary!r} not found")
    deck = args.get("deck")
    command = [shutil.which(cli.binary) or cli.binary, *tanki_global_args()]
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
    ac, cli = AnkiConnect(), TankiCLI()
    status = {"ankiconnect": {"url": ac.url, "reachable": ac.reachable()},
              "tanki": {"binary": cli.binary, "found": cli.available()},
              "anki_base": anki_base(), "profile": anki_profile(), "media_dir": media_dir(),
              "notetype": dict(zip(("name", "front", "back"), notetype()))}
    decks = None
    if status["ankiconnect"]["reachable"]:
        decks = ac.call("deckNames")
        status["save_via"] = "ankiconnect"
    elif cli.available():
        proc = cli.run("--json", "decks")
        if proc.returncode == 0:
            decks = [d.get("name") for d in json.loads(proc.stdout)] if proc.stdout.strip() else []
            status["save_via"] = "tanki import"
        else:
            status["save_via"] = None
            status["problem"] = TankiCLI.LOCKED.get(proc.returncode, proc.stderr.strip()[:300])
    status["decks"] = decks
    return status


CARD_ITEM = {
    "type": "object",
    "properties": {
        "front": {"type": "string"},
        "back": {"type": "string", "description": "One physical line; HTML allowed (<br>, <ol><li>, <code>)."},
        "tags": {"type": "string", "description": "Lowercase slugs separated by spaces."},
    },
    "required": ["front", "back", "tags"],
    "additionalProperties": False,
}
SOURCE_PROPS = {
    "cards": {"type": "array", "items": CARD_ITEM},
    "file": {"type": "string", "description": "A Front<TAB>Back<TAB>Tags .txt file instead of 'cards'."},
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
     "Validate flashcards and import them into Anki (via AnkiConnect if running, else tanki import). "
     "Refuses to import anything if any card has an error. Duplicates of existing notes are skipped. "
     "Cards given inline are also appended to a .txt record.",
     {"type": "object", "properties": {
         **SOURCE_PROPS,
         "deck": {"type": "string", "description": "Target deck, e.g. 'Tutor::Rust ownership'. Created if missing."},
         "vault_root": {"type": "string", "description": "With 'file' and no 'deck': derive the deck "
                                                         "from the file's folder relative to this root."},
         "deck_prefix": {"type": "string", "description": "Parent deck prepended to a derived deck."},
         "record_file": {"type": "string", "description": "Where to append inline cards as .txt."},
         "dry_run": {"type": "boolean"},
     }, "additionalProperties": False}),
    ("open_tanki", tool_open_tanki,
     "Open tanki in a new terminal tab (herdr, tmux, zellij, kitty, wezterm, or a new window), "
     "reviewing 'deck' if given. Only when the user asks to open tanki.",
     {"type": "object", "properties": {"deck": {"type": "string"}}, "additionalProperties": False}),
    ("anki_status", tool_anki_status,
     "How cards would be saved right now (AnkiConnect or tanki import), the profile, media folder and decks.",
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
