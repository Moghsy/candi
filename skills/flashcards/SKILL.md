---
name: flashcards
description: "Write strict, readable, explanatory Anki flashcards (Front<TAB>Back<TAB>Tags, HTML-safe) from a note, a lesson, a tutor session or other verified material, then validate and import them into Anki/tanki with the candi tools. Use when the user asks for flashcards or Anki cards, asks to save cards from a session or note, or another skill (study-notes, tutor) reaches its flashcard step. Not for cards from memory or unstated assumptions."
---

# Flashcards

Write cards that **teach as well as test**, keep them strictly importable, then save them
to Anki through the candi MCP tools. Cards are derived from a source of truth (a note,
a lesson that was actually taught, verified material), never from memory alone.

## Where cards come from

- **From a note** (study-notes workflow): the finished note is the authority for
  terminology, order and scope. Do not card anything the note does not contain.
- **From a tutor session**: only what was actually taught and checked, using the
  course's key points and their cited sources. Misconceptions the learner showed make
  excellent contrast cards ("Why is X *not* Y?").
- **From user-supplied material**: stay within its depth (see `core` below).
- If material is missing or a fact cannot be traced to the source, leave it out or ask.
  Never invent facts, examples or exam questions.

## Format: non-negotiable

Each card is `Front<TAB>Back<TAB>Tags`, with an optional fourth `Source` column:

- One card per physical line; two tab separators (three with a source); front, back and
  tags are never empty.
- Tabs are separators only, never inside a field. No raw line breaks inside a field:
  use `<br>` for visual line breaks.
- **No links** of any kind: no Obsidian `[[wikilinks]]`, no Markdown `[text](url)`.
- **No Markdown**: Anki shows `**bold**` and `` `code` `` literally. Use HTML.
- **Math**: `\( ... \)` inline, `\[ ... \]` display. Never `$...$` or `$$...$$`.
- **Tags** are required on every card: lowercase slugs separated by spaces
  (`week-08 core`, not `Week 08` or `core,exam`). `::` hierarchy is allowed
  (`rust::ownership`).
- **HTML** is welcome when it helps, kept simple: `<br>`, `<b>`, `<i>`, `<ol><li>`,
  `<ul><li>`, `<code>`, `<pre><code>`, `<table>`, `<img>`.
  - Write literal tags when you mean HTML. Escape `<` and `>` as `&lt;` `&gt;` only
    for non-HTML text such as `Vec&lt;T&gt;`, token notation or code operators.
  - Inline `<code>...</code>` for names, short expressions and signatures.
  - `<pre><code>...</code></pre>` for multi-line snippets, still on one physical line
    with `<br>` between code lines.
- **Images**: reference by bare filename only, `<img src="diagram.png">`, and pass the
  image's absolute path in `media_files`; candi stores it in Anki's media folder.
- **Source** (recommended): a short plain-text citation of where the card's content
  comes from, e.g. `The Rust Book, ch. 4.1` or `Lecture 8, slides 12-14`. It is shown
  small under the answer (candi's `Candi` note type has a Source field). Never a link.

## What makes a good card

**Readability is required, not optional.** A clear prompt; an answer that is easy to
scan. Split dense prose with short labels, `<br>`, lists or separate focused cards.

**Explanatory over isolated facts.** Prefer answers that give the core idea, why it
matters, how it works, what problem it solves, and the consequence, pitfall or contrast
that follows. Add an example when it makes the idea concrete.

**Self-contained.** The learner should be able to answer without first knowing other
cards: explain the process directly in the answer instead of assuming separate cards
define its steps, helper functions or terms.

**Fewer, richer cards.** One strong explanatory card per central concept before any
smaller supporting cards. Merge small cards that test fragments of the same mechanism.
Make a card longer only when the extra explanation helps the learner understand,
remember or apply the idea, never by adding unrelated facts. If a concept needs
several cards, keep each focused on one learnable point.

**Processes and mechanisms.** Ask for the whole process ("What happens during a
context switch?") and answer with `<ol><li>...</li></ol>`, each step saying what
happens and why. Use ordered lists instead of comma-heavy prose for any long list. For
large process cards, look for a diagram in the source or note and include it; with
several images, put each next to the step it illustrates rather than grouping them.

**Code.** When the source contains or strongly supports one, include a short, focused
example that distinguishes the mechanism, the syntax, or when an operation is
triggered. Prefer asking how or why a worked pattern works over naming its syntax.
Avoid large copied blocks unless the example itself is essential.

**Direct recall over vague prompts.** "What does X guarantee and why?" beats "Discuss
X". Intuition cards are rare and must add real value.

## Choosing cards

- Cover definitions, high-level processes, mechanisms, concepts, comparisons,
  invariants, algorithms, formulas and reusable revision facts.
- **Prioritise** explanatory high-level cards (processes, mechanisms, relationships,
  comparisons, how and why) over low-level fact recall. Keep low-level fact cards only
  when they are core, high-value, or needed to support a larger concept.
- **`core` tag**: only when the source itself makes the point central: titles, recaps,
  repeated emphasis, guideline callouts, direct lecture framing, or a tutor key point.
- **Stay within the source's depth.** When slides or a PDF are the main source,
  background that goes deeper may be included only as non-`core`, and must not crowd
  out source-tested material.
- **`practice` tag**: practice questions, worked exercises and exam-style problems
  belong in cards only when the source supports them, and every such card is tagged
  `practice`. Otherwise keep them in Markdown notes. Never invent exam questions.
- No redundant cards that test the same fact in different words.

## Saving to Anki with candi

1. **Write** the cards (inline as a list, or as a `.txt` file in the study-notes
   workflow).
2. **Review** them against the checklist below; rewrite or drop weak cards.
3. **Save** with `save_cards`. It validates first and imports nothing if any card has
   an error; fix what it reports and call it again. Warnings (Markdown, stray `<T>`,
   unbalanced tags, very long backs) should be fixed too.
   - Inline cards: `save_cards(deck=..., cards=[{front, back, tags, source, id}],
     extra_tags=...)`. `id` is optional: a stable name for the card within the deck
     (e.g. `kp-12`), so a later save updates it even if its front was reworded.
     A `.txt` copy is appended to a record file it reports.
   - A cards file: `save_cards(file=..., deck=...)`, or `vault_root=...` to derive the
     deck from the folder (`Course/Week 08/cards.txt` becomes `Course::Week 08`), with
     an optional `deck_prefix`.
4. **Report** the deck and what was added, updated, skipped (and why) or left stale.

**Saving again is safe.** candi remembers which Anki note each card became. Saving the
same cards again (same `id`, else same front, from the same file or into the same deck)
**updates** those notes in place, keeping their review history; unchanged cards are
left alone. So to improve a card, edit it and save again; do not add a second version.
- A front that already exists in a note candi did not make is skipped, never overwritten.
- For a file, cards that were saved from it before but are gone from it are reported as
  `stale`. Delete them with `prune=true` only when the user removed them on purpose.
- **Undo**: every save is a batch. If the user wants the cards just saved gone (or a
  bad edit reverted), call `undo_import` (newest batch by default; `list_imports`
  shows the batches). It deletes what the batch added, restores what it updated and
  re-adds what it pruned.
5. **Only if the user asks** to open tanki, call `open_tanki` (with the deck to review
   it). If `save_cards` reports that the collection is open, tell the user: close tanki
   or Anki, or enable `[connect] in_tui = true` in tanki's config so saving works while
   it runs.

`anki_status` shows how cards would be saved right now, the profile and the decks.

## Checklist before saving

- Every card is traceable to the source; nothing invented.
- Every prompt is clear; every answer scans easily (no wall of text, no overloaded scope).
- Mechanism cards explain the steps and are self-contained; examples where they help.
- `core` and `practice` are used only as defined above.
- No duplicates or near-duplicates; low-value cards removed.
- Format: three fields (plus an optional plain-text source), no tabs or links, HTML not
  Markdown, `\( \)` math, slug tags.
