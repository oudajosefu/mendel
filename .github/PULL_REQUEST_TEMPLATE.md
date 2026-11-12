## What and why

<!-- In plain words: what this changes and why. Link the issue it closes, e.g. "Closes #12". -->

## How it was tested

<!-- The commands you ran, e.g. uv run python -m unittest, uv run ruff check ., uv run ty check, npm run build --prefix
web, and any self-checks you ran on the demo couple or your own genomes (say which; never paste their output when it
comes from real genomes). -->

## Checklist

- [ ] The change does one thing; larger changes were discussed in an issue first.
- [ ] `uv run python -m unittest`, `uv run ruff check .`, `uv run ty check` and `node tests/md_check.ts` pass, and
      `npm run build` in `web/` (which type-checks the UI) leaves the committed `web/dist` unchanged.
- [ ] Tests were added or updated, or I explained above why not.
- [ ] The README, `docs/` and `CHANGELOG.md` (Unreleased) are updated where behaviour changed.
- [ ] No new runtime dependencies, and no new network calls unless they are opt-in and documented.
- [ ] Medical and scientific statements cite a source, and new curated data states its licence.
- [ ] **No real genome data, results, names, screenshots of real results or API keys** anywhere: code, tests,
      fixtures, commit messages or this description.
- [ ] I understand every line of this change (AI-assisted work is welcome on that condition).
