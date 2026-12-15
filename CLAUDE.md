# CLAUDE.md — MementoMori

Home Assistant custom integration (public, HACS) to protect the **long-term energy history** (recorder long-term
statistics): scheduled portable copies, copies in other folders, checks and tested restores.
Spelling: always **MementoMori** (one word, both M capital); lowercase `mementomori` only where Home Assistant
requires it (integration domain, folder under `custom_components/`).

## Source of truth
- At the start of every session read `docs/privado/CONTEXTO.md` if it exists (local-only, git-ignored: never commit
  it or copy installation data from it — IPs, entity ids, energy figures, tokens, names — into the repo).
- `docs/DECISIONES.md` holds the agreed design (Spanish). Read it before coding. If code and that file disagree, ask.
  Update it in the same PR when a decision changes.

## People and language
- The owner (GitHub `DioxCorp`) is not a programmer but a veteran PC user: talk to him in Spanish, in plain language,
  ask before any behaviour decision, prefer simple solutions. Everything he reads is in Spanish, including short
  texts between tools and command descriptions.
- Code, comments, commit messages, PRs and README in English. UI strings in `translations/en.json` and `es.json`;
  run-time texts (notifications, errors, CSV headers) in `texts.py`.

## Architecture
- Pure Python core in `custom_components/mementomori/core/` without `homeassistant` imports, fully unit tested;
  thin HA glue (`manager.py` and the platforms).
- Statistics are written only through the recorder APIs (`async_import_statistics`, `async_adjust_statistics`),
  never by editing the database file. Never overwrite rows HA recorded itself unless the user explicitly chose so.
- Long jobs run off the event loop (recorder executor for reads, HA executor for files), one at a time; never
  fast-poll HA. Copies are written one series at a time (memory matters on a Raspberry Pi).
- Only folders named by MementoMori (`mementomori_<date>_<HHMM>_<kind>`) are ever deleted or replaced.

## Safety with real installations
- The owner's production HA: read freely; change only when he asks, and take a fresh copy before any write to
  statistics (details in the private context).
- Rehearse every statistics write in the Docker test HA (`docker compose up -d`, see `dev/README.md`) first.

## Workflow
- Branch + PR to `main`; never push to `main` directly; small commits; tests before every PR.
- Tests: `/home/claude/gaussolar/.venv/bin/python -m pytest -q -p no:cacheprovider` (no venv of its own:
  `python3 -m venv` is not available here). The core is imported as `core`; HA tests use
  pytest-homeassistant-custom-component.
- Releases: bump `version` in `manifest.json`, tag `vX.Y.Z` (betas `vX.Y.ZbN` as GitHub pre-releases, which HACS
  shows to users who enable beta versions).
- Do not set `ANTHROPIC_API_KEY` in this environment.
