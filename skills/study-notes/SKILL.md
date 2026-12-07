---
name: study-notes
description: "Create or revise detailed tutorial-style Obsidian study notes from lecture PDFs, slides, readings, transcripts or other source material, with carefully cropped source images, optional HTML visualisations, and strict Anki flashcards imported into Anki/tanki (unless told not to). Use when asked to teach, explain, walk through or make notes from lecture material or sources, to revise a note against its sources, or to turn several connected lectures into one note. Not for cleanup without sources or small unrelated edits."
---

# Study notes

Turn source material into technically correct, Obsidian-friendly study notes that teach
the topic in depth, then derive flashcards from the finished note and save them to Anki.
**The note is the primary output and the source of truth**; cards come second.

## When to use

Use for:

- new study notes from lectures, slides, PDFs, readings, transcripts, screenshots or
  rough notes;
- revising an existing note against source material;
- teaching or walking through lecture material as durable notes, including several
  lectures that build on each other as one connected topic;
- note-only output when the user asks for notes only.

Do not use for: flashcards from memory or unstated assumptions; small edits unrelated to
source-based notes; formatting or cleanup with no source material.

## Before starting

Ask one short question only if it is genuinely unclear:

- which note to update, or where a new note should go;
- new note or revision of an existing one;
- whether to skip flashcards (only if the wording is ambiguous about note-only output);
- which tags to use, when they cannot be inferred from context or folder names.

Also ask before proceeding when the source is missing or unreadable, several
destination notes are plausible, folder conventions are unclear, or writing cards could
overwrite or conflict with an existing cards file.

## Workflow

1. **Read the local conventions.** Inspect the target folder and obey the nearest
   `AGENTS.md` (or `CLAUDE.md`); it overrides this skill where they differ.
2. **Read the source closely** before writing anything.
3. **Plan the flow.** Follow the source order, unless combining or reordering sections
   makes the concept clearly easier to learn.
4. **Verify what you will assert.** Facts come from the source. Where the source is
   terse, ambiguous or seems wrong, check it against a reliable reference (official
   docs, standards, textbooks) and say so in the note; never fill a gap from memory
   without checking. Background beyond the source is marked as such.
5. **Extract images** from visual sources (rules below).
6. **Write or revise the note** in the teaching style below.
7. **Stop here** if the user asked for notes only or no flashcards.
8. **Otherwise make flashcards from the finished note**, not from half-processed
   source material, following the `flashcards` skill, and save them with candi.

## Teaching style

Teach a capable student who wants depth, not a short overview.

- Build a connected narrative across slides and lectures when topics build on each
  other.
- Start with prerequisite context when the lecture assumes earlier material.
- Define important terms before relying on them.
- Explain mechanisms step by step: systems, algorithms, pipelines, memory behaviour,
  proofs, performance models.
- Use concrete examples, code snippets, small calculations, counterexamples and edge
  cases where they make the concept clearer.
- Call out subtle distinctions explicitly: similar terms, common misconceptions, exam
  traps.
- Prefer readable tables for comparisons; short text blocks and code fences for
  timelines, instruction sequences, memory interleavings, equations and pipeline
  diagrams.
- Close lecture-based notes with an **exam-style summary** separated into definitions,
  mechanisms, trade-offs and formulas.

## Note rules

- Preserve Obsidian structure, `[[Wikilinks]]`, existing embeds, attachments and useful
  links.
- Prefer technically correct, detailed, readable notes over brief summaries; for
  lecture material, the teaching style over compressed bullets.
- Follow the source closely in terminology, order and assumptions. Do not add
  unsupported facts beyond what the source (and an existing note) justify.
- Fenced code blocks always carry a language tag.
- Math: `$...$` and `$$...$$` in notes, unless a nearer `AGENTS.md` says otherwise.
  (Cards use `\( \)` and `\[ \]` instead.)
- HTML in notes is fine when it materially improves clarity or layout and still renders
  in Obsidian preview.
- Practice questions, worked exercises and exam-style problems stay in Markdown notes
  (a practice note, or a section with solutions) unless they become `practice`-tagged
  cards.
- When revising: keep edits as small as possible; avoid renames, moves and broad
  formatting churn.

## Images from slides and PDFs

- Never embed a PDF slide or page as the note's visual. Extract the page as an image
  file and embed that.
- Prefer diagrams, figures, timelines, tables, architecture sketches, pipeline layouts
  and visual examples over decorative content.
- Crop for focus only when the crop clearly preserves everything important. Never cut
  off labels, axis text, arrows, legends, table rows, code lines, equations, bullets or
  explanatory text, and never cut through an element, word, line, cell, arrow or shape.
- If a diagram and its explanatory bullets are tightly coupled, keep both.
- If a safe tight crop is uncertain, use a larger content-area crop or the full slide.
- **Inspect every crop** after generating it, as an image; do not trust coordinates.
  For text-heavy crops, OCR or otherwise compare the text against the source to catch
  truncation. Re-open any regenerated crop and confirm all four edges have padding.
- Place each image next to the explanation it supports, with a short caption saying
  what it shows.

## HTML visualisations

When the user asks for a visualisation, simulation, interactive diagram, timeline,
graph, animation or step-through:

- Create a standalone `.html` file near the note (or source folder), self-contained:
  inline CSS and JavaScript, no network dependencies, no build step.
- Embed it in the note with an Obsidian-compatible iframe using an absolute `file:///`
  path, `width="100%"`, and a height that makes it usable without much scrolling:

  ```html
  <iframe src="file:///absolute/path/to/visualisation.html" width="100%" height="640"></iframe>
  ```

  If the vault already embeds a visualisation this way, follow that note's pattern.
- Make it explanatory, not decorative: labels, legends, controls, step-by-step state,
  short explanatory text.
- Keep it readable on desktop and mobile: responsive layout, no fixed-width-only
  content, controls usable inside the iframe.

## Flashcards

Follow the **flashcards** skill for every card rule (format, readability, selection,
`core` and `practice` tags) and for saving. In this workflow specifically:

- Derive cards **only from the finished note**; do not card details the note lacks.
- Write them to a `.txt` cards file beside the note (or the user's usual cards file;
  check before overwriting or appending to an existing one).
- Save with `save_cards(file=..., vault_root=<vault root>)` so the deck mirrors the
  folder (`Course/Week 08/cards.txt` becomes `Course::Week 08`), or pass `deck`.
- Images in cards: pass the extracted image files in `media_files` and reference them by
  filename.
- Give each card the fourth `Source` column (e.g. `Lecture 8, slides 12-14`).
- When the note is revised, revise the cards file and save it again: changed cards are
  updated in Anki in place (review history kept). If cards were removed from the file,
  `save_cards` lists them as `stale`; pass `prune=true` to delete them from Anki.

## Output

In chat, in this order:

1. One line on what was created or updated.
2. The note, or a concise summary of the changes.
3. The cards file path, the Anki deck, and how many cards were added or skipped
   (unless flashcards were declined).

Files: `.md` for notes, `.txt` for flashcards, `.html` for visualisations.

## Quality checks before finishing

- The note reads cleanly in Obsidian: wikilinks, headings, lists, code fences and math
  consistent.
- Lecture material is taught as a connected tutorial, not a slide summary.
- Every assertion traces to the source, or is checked and marked as background.
- Useful images were included where practical; every crop was inspected and clips
  nothing; images are files, not PDF embeds.
- Any visualisation exists, the iframe's `file:///` path is correct, and it renders.
- Unless declined: cards come from the note, pass `save_cards` validation with no
  errors or warnings, and weak, duplicate or hard-to-read cards were rewritten or
  removed.
