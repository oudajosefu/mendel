# Contributing to Mendel

Thank you for helping. Mendel is deliberately small and plain: the Python standard library plus the bcftools,
samtools and htslib command-line tools, and a web UI in React with no other libraries. The UI is built ahead of time
into `web/dist`, which is committed, so running Mendel needs only Python. Contributions that keep it that way are the
easiest to accept.

## Privacy comes first

* **Never commit, paste or attach real genome data**, yours or anyone else's: no VCF, gVCF, BAM or FASTQ contents,
  genotypes, results, haplogroups, relationships, screenshots of real results, or names tied to any of these.
  Issues, pull requests and commits are public and permanent.
* Use synthetic data in tests, fixtures, screenshots and bug reports: the demo genome (`mendel demo`) or a few
  hand-written VCF records.
* `data/` (genomes and results) and `resources/` (downloaded reference data) are git-ignored. Check `git status`
  before you commit.
* No telemetry, and no new network calls unless they are opt-in and documented.
* No new runtime dependencies. The optional `anthropic` SDK for Claude in Ask AI is the one exception, and the web UI
  bundles only React; if you think another is needed, open an issue first.

## Development setup

Mendel is a [uv](https://docs.astral.sh/uv/) project: `uv sync` installs it, with its `mendel` command and the
development tools pinned in `uv.lock` (ruff, ty, and the `anthropic` SDK for Claude in Ask AI), into `.venv`, and
`uv run <command>` runs a command there. Change the tools with `uv add --dev` or `uv lock --upgrade-package`, which
update `pyproject.toml` and `uv.lock` together.

```bash
git clone https://github.com/oudajosefu/mendel.git
cd mendel
uv sync
brew install bcftools samtools htslib            # or: sudo apt-get install bcftools samtools tabix
```

The unit tests need nothing else. To run the app you also need the reference data (about 3 GB, downloaded once):

```bash
uv run mendel setup
uv run mendel demo       # imports a synthetic demo couple, so you can try Mendel without a genome
uv run mendel serve
```

To keep your own genomes apart from a development checkout, point Mendel at other folders:
`MENDEL_DATA=/path/to/data MENDEL_RESOURCES=/path/to/resources uv run mendel serve`.

### The web UI

The UI is React and TypeScript in `web/src` (`App.tsx` holds the shell and the routes, `pages/` a file per area,
`store.ts` the state that outlives a page: the genomes, the opt-ins and Ask AI's conversations). Vite builds it into
`web/dist`, which `mendel serve` serves. To change it you need Node.js 22.18 or newer:

```bash
cd web
npm ci            # the build tools, into web/node_modules
npm run dev       # the UI with hot reload at http://127.0.0.1:5173, over the API of a running mendel serve
npm run build     # type-checks the UI (tsc -b), then writes web/dist: commit it with your change
```

The TypeScript is strict (`web/tsconfig.app.json`). JSON from the API is typed `Json` (in `store.ts`), as loosely as
the Python side types it; the state, props and helpers have exact types. `npm run dev` only strips the types, so it
shows a page whatever its type errors: `npm run build` and your editor report them.

`npm run dev` uses the API of `mendel serve` on its default port; for one started with `--port 8800`, run
`MENDEL_API=http://127.0.0.1:8800 npm run dev`. A sensitive section stays behind `<Gate>` (in `web/src/ui.tsx`), in
every place it can appear.

## Checks

Run these before opening a pull request. CI runs the same on Linux and macOS.

```bash
uv run python -m unittest                              # unit tests: no genomes or reference data needed
uv run ruff check .                                    # lint, including that every function is annotated
uv run ty check                                        # type-check the Python code
npm run build --prefix web && git status -s web/dist   # the UI type-checks and builds, and web/dist is up to date
node tests/md_check.ts                                 # Ask AI's Markdown renderer and its chromosome links
uv run python -B -m mendel.ai_claude                   # Ask AI's loop against a scripted model, no API calls
```

Each analysis module also has a self-check that runs on the genomes you have imported after `mendel setup`, such as
the demo couple. The checks that compare parents with their children need a real trio:

```bash
uv run python -B -m mendel.health    # also: carrier, pgx, traits, haplogroups, ancestry, prs, roh, explorer, chromosomes, couple, ai
```

Their output can include genotypes and haplogroups of the people imported, so never paste it publicly when it comes
from real genomes. Never run real Ask AI questions in tests: they spend the account's credit, and the scripted
self-check covers the agent loop.

## Code

* Python 3.11 or newer, standard library only. Follow the style of the code around you: short functions, a
  docstring that says what and why, and a comment wherever a rule comes from a guideline or a paper.
* Annotate every function: ruff checks that each one is, and ty that the annotations hold. JSON-shaped data (results,
  API payloads, variant dicts) is `dict[str, Any]`; a genotype call is `core.Call`. ty is also a language server for
  your editor: Astral's ty extension for VS Code, or `uv run ty server` for any editor that speaks LSP; both read
  `[tool.ty]` in `pyproject.toml`.
* Every reported result carries an evidence grade and its limitations. Say "not found" only where the region was
  certified as covered; otherwise say "not assessed".
* Curated tables in `mendel/data/` cite a source for every entry and stay within their sources' licences.
* The UI loads nothing from other sites (its Content-Security-Policy allows `'self'` only).
* Sensitive sections (hereditary cancer, APOE, polygenic scores, relatedness and homozygosity) stay opt-in, in the UI
  and in Ask AI.

## Pull requests

* Keep each pull request to one concern. For a new feature, or anything that changes consent, disclosure or medical
  wording, open an issue first so the approach can be agreed before you build it.
* Add or update unit tests for logic that can be tested without a genome, and say which self-checks you ran.
* Update the README, `docs/` and the Unreleased section of `CHANGELOG.md` when behaviour changes.
* Write commit messages with a short imperative subject and a body that explains why.
* Work done with AI assistance is welcome, as long as you have reviewed, understood and tested every change.

## Adding an AI provider

A provider is one module and one entry in `ai.PROVIDERS`; see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#ask-ai).

## Security and conduct

Report security problems privately as described in [SECURITY.md](SECURITY.md), never in a public issue. Everyone
taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Licence

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
