# candi

Flashcards and study notes for Anki, for coding agents (Claude Code and Codex). Your
agent writes strict, explanatory cards and **saves them straight into your Anki
collection** through [tanki](https://github.com/Moghsy/tanki) (or Anki desktop with
AnkiConnect), and can open tanki in a new terminal tab to review them.

It works on its own and with the [tutor](https://github.com/Moghsy/tutor) plugin: at the
end of a tutoring session, the tutor turns what you learned into cards.

## What's inside

| Part | What it does |
|---|---|
| **`flashcards` skill** | The card-writing rules: one line per card (`Front<TAB>Back<TAB>Tags`), HTML not Markdown, `\( \)` math, slug tags, explanatory and self-contained answers, `core` and `practice` tags, and a checklist before saving. |
| **`study-notes` skill** | Turns lecture PDFs, slides and readings into detailed tutorial-style Obsidian notes with carefully cropped images and optional HTML visualisations, then makes cards from the finished note. |
| **`candi` MCP server** | `save_cards` validates and imports in one step. Also `validate_cards`, `open_tanki` and `anki_status`. Python 3 standard library only. |

### How saving works

`save_cards` refuses to import anything if a card breaks the format rules (tabs or line
breaks inside a field, links, `$` math, non-slug tags, missing images, duplicate fronts),
and warns about cards that would read badly in Anki (Markdown, a stray `<T>`, unbalanced
HTML, very long answers). Then it imports:

1. through **AnkiConnect** if something answers at `http://127.0.0.1:8765`: Anki
   desktop with the add-on, `tanki serve`, or tanki's TUI with `in_tui = true`;
2. otherwise through **`tanki import`**, which needs the collection closed.

Decks are created if missing. Duplicates of existing notes are skipped and reported,
never overwritten. Images are copied into the profile's `collection.media`. Cards passed
inline are also appended to a `.txt` record in `~/.local/share/candi/records/`.

### Opening tanki

When you ask, `open_tanki` opens tanki in a new tab of whatever you're running:
**herdr**, tmux, zellij, kitty or WezTerm, or else a new Ghostty, GNOME Terminal or
kitty window. Set `CANDI_TERMINAL_CMD` (for example `foot -e {cmd}`) to use something
else.

## Requirements

- **Python 3.8+** as `python3` (3.11+ to read tanki's config for the profile name).
- **tanki** on your `PATH`, or Anki desktop with the AnkiConnect add-on.
- Claude Code and/or Codex.

## Install in Claude Code

One command (Claude Code 2.1.275 or later):

```bash
claude plugin install candi --marketplace Moghsy/candi
```

Or from inside Claude Code:

```
/plugin marketplace add Moghsy/candi
/plugin install candi@candi
```

Or from a local clone:

```bash
git clone https://github.com/Moghsy/candi.git ~/projects/candi
claude plugin marketplace add ~/projects/candi
claude plugin install candi@candi
```

Restart Claude Code, then check `/mcp` shows `candi` connected. The skills appear as
`candi:flashcards` and `candi:study-notes`.

**Update:** `claude plugin marketplace update candi`, then restart.
**Remove:** `claude plugin uninstall candi@candi`.

## Install in Codex

```bash
git clone https://github.com/Moghsy/candi.git ~/projects/candi
~/projects/candi/scripts/install-codex.sh
```

This copies both skills into `~/.codex/skills/`, backs up `~/.codex/config.toml` to
`config.toml.bak-candi`, and registers the server:

```toml
[mcp_servers.candi]
command = "python3"
args = ["/home/you/projects/candi/server/candi_server.py"]
```

It is safe to re-run. Keep the clone where it is (the config points into it). Restart
Codex afterwards.

**Update:** `git -C ~/projects/candi pull && ~/projects/candi/scripts/install-codex.sh`

## Recommended tanki setting

While tanki's TUI is open it holds the collection, so a plain `tanki import` can't
write to it. To let your agent save cards while you are studying, have tanki serve
AnkiConnect from the TUI. In `~/.config/tanki/config.toml`:

```toml
[connect]
in_tui = true
bind = "127.0.0.1:8765"
```

Without it, candi still works whenever tanki and Anki desktop are closed, and tells
you what to do when they're not.

## Using it

| Say | What happens |
|---|---|
| "make flashcards from this note" | Cards from the note, validated, imported into a deck that mirrors its folder |
| "make study notes from week 8's slides" | Tutorial note with images, then cards (say "notes only" to skip them) |
| "save flashcards" (at the end of a tutor session) | Cards from what was taught, into `Tutor::<topic>` |
| "open tanki" | tanki in a new tab, reviewing the deck you just saved to |
| "is anki ready?" | `anki_status`: how cards would be saved, profile and decks |

## Configuration

All optional, set in the MCP server's environment:

| Variable | Default |
|---|---|
| `CANDI_BACKEND` | `auto` (AnkiConnect, else tanki); or `ankiconnect`, `tanki` |
| `CANDI_ANKICONNECT_URL`, `CANDI_ANKICONNECT_KEY` | `http://127.0.0.1:8765`, none |
| `CANDI_TANKI` | `tanki` |
| `CANDI_ANKI_BASE`, `CANDI_PROFILE` | where Anki keeps profiles; tanki's last profile |
| `CANDI_NOTETYPE`, `CANDI_FRONT_FIELD`, `CANDI_BACK_FIELD` | `Basic`, `Front`, `Back` |
| `CANDI_RECORDS_DIR` | `~/.local/share/candi/records` |
| `CANDI_TERMINAL_CMD` | auto-detected |

## Development

```bash
python3 -m unittest discover -s tests
```

Integration tests create a throwaway tanki profile and config in a temporary folder, so
they never touch your collection. They are skipped when tanki isn't installed.
