# Lector

A reader for German and Latin books. Hover any word to see its dictionary form, part of speech, the exact form
it has here (case, number, gender, or person/tense/mood), what it means in this sentence and what it does in it.
Click a word to pin the card, save the word, or ask Claude a question about it.

## Running it

- Double-click the **Lector** shortcut on the Desktop (or in the Start menu). It opens in its own window; closing
  the window stops the app.
- If something goes wrong, double-click `start.bat` in this folder to see the error messages.
- `make_shortcut.ps1` recreates the shortcuts (right-click > Run with PowerShell) if the folder moves.

## How it works

- `app/text.py` turns .txt, .pdf and .epub files into chapters of lines (poetry) or paragraphs (prose).
- `app/sources.py` imports from the web: a whole work from a Zeno.org contents page, Project Gutenberg plain text,
  or the main text of any other page (The Latin Library, Wikisource).
- `app/analyze.py` sends each passage (about 5 lines, or 70 words of prose) to Claude, which parses every word in
  context and translates each line. Results are saved in `data/library.db`, so every passage is paid for once.
  Passages are analyzed as you approach them; **Prepare…** in the reader does a chapter right away, or the whole
  book as a half-price batch.
- `app/dictionary.py` is the offline German dictionary from Deutsch lernen (Wiktionary via kaikki.org, CC BY-SA),
  shown alongside Claude's reading and instantly before it arrives.
- The Claude API key lives in `.env` (`ANTHROPIC_API_KEY=...`) and can be changed under Settings.

Costs with the default "Fast" quality (Claude Haiku): about 6.5¢ per 1,000 words, so ~$9 for the whole Ilias read
live, or ~$4.70 prepared as a batch.

## Testing without touching the library

    .venv\Scripts\python tools\devserver.py <some empty folder>

runs a second copy on http://127.0.0.1:8792 with its own data folder.
