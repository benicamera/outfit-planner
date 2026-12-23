# AGENTS.md

Instructions for AI coding agents working in this repository. `CLAUDE.md` imports this file, so keep shared guidance here.

## Project

`outfit-planner` is a Python web app. Every day it curates **three outfits** for the user (fewer when the wardrobe makes fewer, with a note on what to add), composed only from the user's **clothing collection** (wardrobe). Curation takes into account:

- the user's **previously chosen outfits** (their taste),
- the day's **weather**,
- the user's **appointments** (the occasions the outfit must suit).

Each curated outfit is **visualized with an image-generation model** (e.g. FLUX). The outfit the user picks is recorded and feeds future curation.

The app is **single-user**: no user ids in the domain, ports or data; the user's location and time zone are configuration. Curation is **rule-based** (a pure `RuleBasedCurator` in the domain); an LLM curator may be added later as an adapter behind the same port.

Stack decisions so far:

| Concern | Choice |
| --- | --- |
| Tooling | uv (Python, dependencies, lockfile), pytest, ruff (lint + format), pyright, Playwright (browser tests of the web UI) |
| Weather | Open-Meteo (no API key) |
| Appointments | a private ICS feed URL (works for Google, Outlook, iCloud), parsed with `icalendar` and expanded with `recurring-ical-events` |
| Outfit images | Black Forest Labs API: FLUX virtual try-on on the user's photo once they set one, else FLUX.2 [pro] with the item photos as reference images; photos shrunk and merged with OpenCV (`opencv-python-headless`) |
| UI | CLI (argparse) and a web UI: Flask with Jinja templates, server-rendered, started on demand by `outfit-planner serve` (decided 2026-12-18) |
| Background work | the OS scheduler (cron, Windows Task Scheduler) runs short CLI commands; no daemon, because the app will most likely run on low-end hardware |
| Database | JSON files in a data folder (`wardrobe.json`, `days/`, `photos/`, `user/`, `images/`, `renders.json`, `costs.json`), chosen for the CLI |

The domain and application layers are tested with the in-memory fakes in `tests/fakes.py`. The adapters so far are the CLI, the web UI (`adapters/inbound/web/`), file storage (JSON files and photos), the Open-Meteo weather and city search, the ICS calendar feed (`adapters/outbound/calendar/ics_feed.py`, tested against a local feed server in `tests/adapters/fake_feed.py`), the system clock and the BFL image generator (`adapters/outbound/imaging/bfl_flux.py`, tested against a local fake of the API in `tests/adapters/fake_bfl.py`). With a photo of the user it asks FLUX virtual try-on (`flux-tools/vto-v2`), with the item photos merged on one white canvas (`imaging/collage.py`); without one, with `try_on` off or with `scene_from_appointments` on, it asks the configured model, FLUX.2 [pro] by default or `flux-3.1-image`. Its settings are the `imaging` section of `settings.json`; the BFL API key is a secret and stays out of it. The image generator is wired into the composition root: its port never waits (`start` returns a job token, `check` asks once), `RenderDayImages` starts the day's renders and `CollectImages` stores the finished ones. The OS scheduler runs `outfit-planner render` daily and `outfit-planner collect` every few minutes (`outfit-planner schedule` prints the entries). Do not add a long-running process, a background thread that waits on renders, or a blocking poll: the app targets low-end hardware (see the decision in `docs/architecture.md`). The API key comes from `BFL_API_KEY` or the file `bfl_api_key` in the data folder. The calendar feed URL is a secret too, because it grants read access to the calendar: it comes from `OUTFIT_PLANNER_CALENDAR_URL` or the file `calendar_url` in the data folder, never from `settings.json`, and no message names it. Without it the app curates without appointments. The weather, city search and calendar adapters fetch through `adapters/outbound/http_fetch.py`, which bounds the whole request in time and size; use it for a new outbound GET. The web UI is Flask with Jinja templates (decided 2026-12-18, see `docs/architecture.md`): `outfit-planner serve` runs it in the foreground, bound to 127.0.0.1 by default and without a login, because the app is single-user. Any other address needs a password (`OUTFIT_PLANNER_PASSWORD` or the file `password` in the data folder), which the app then asks for; requests must name this machine (an IP address, `localhost`, the bound host or a `--allow-host` name), and every response carries the security headers set in `web/app.py`. Every request that calls use cases holds the data folder's lock, as the CLI does. Pages are server-rendered forms that post and redirect; JavaScript only asks every ten seconds for pictures that are being drawn and confirms retiring an item. The Settings page edits `settings.json` and the two secrets (written to `bfl_api_key` and `calendar_url`, readable by the user only, never shown again; an environment variable still wins). A typed BFL key is tried with BFL's free credits request (`GET /v1/credits`), never a render, before the lock is taken; the page shows whether BFL accepted it, and the key is saved whatever BFL answers. The form is read back into a raw settings object and validated by `parse_settings`, so it has no rules of its own; after a save the server rebuilds its `App`. A new data folder opens on a guided setup (`/setup`): Today sends the browser there while there is no `settings.json` (step one, the city, found by name with Open-Meteo's geocoding API asked for English names, or skipped) or no active item (the first clothes); an optional BFL key with a cost note comes between. The Settings page has the same city search. `OUTFIT_PLANNER_GEOCODING_URL` points the search at another server, as the tests do with `tests/adapters/fake_geocoding.py`. Do not add a build step, a single-page app or assets from a CDN; the Archivo font is self-hosted.

## Pull requests

Whenever you change the UI, put screenshots in the pull request description: commit them under `docs/screenshots/` on the branch and link them with `?raw=true` URLs of the commit. Show the desktop and the phone width, and a refused or empty state when the change has one.

## Architecture: hexagonal (ports and adapters)

The codebase must follow hexagonal architecture. The core rule is the direction of dependencies:

- **Domain** (entities, value objects, domain services) depends on nothing outside the standard library. No framework, ORM, HTTP, or database imports.
- **Application** (use cases) depends only on the domain and on **ports**, the abstract interfaces it needs (e.g. a repository for outfits, a clock, an image store). Define ports as `typing.Protocol` or `abc.ABC` next to the code that uses them.
- **Adapters** implement or drive ports and are the only place frameworks appear:
  - *Inbound/driving* adapters (HTTP routes, CLI) translate requests into use-case calls.
  - *Outbound/driven* adapters (database repositories, external APIs, file storage) implement ports.
- A **composition root** wires concrete adapters into use cases at startup. Nothing else instantiates adapters.

Practical consequences:
- Business logic belongs in the domain or use cases, never in route handlers or ORM models.
- Framework/ORM models are adapter details; map them to and from domain objects at the boundary.
- Use cases and domain code are testable with in-memory fakes of the ports, without a web server or database.

### How the product maps onto the hexagon

Curation (choosing three outfits from the wardrobe given history, weather, and appointments) is the core of the app and belongs in the domain/application layers. Every external source is an outbound port, so the curation logic never knows which provider is behind it:

| Concern | Port (outbound) | Example adapters |
| --- | --- | --- |
| Clothing collection | wardrobe repository | JSON file, in-memory fake |
| Item photos (required, one per item) | item photo store | filesystem/object storage |
| Daily suggestions, choices (= history) | suggestion repository | JSON files, in-memory fake |
| Weather | weather provider | a weather API |
| Appointments | calendar / appointment source | a calendar API, manual entry |
| Curation | outfit curator | rule-based (in the domain), later an LLM |
| Outfit images | outfit image generator, image store | FLUX or another image model; filesystem/object storage |

Past outfits are not a separate store: each day's `DailySuggestion` records every round of offered outfits, three or as many as are new (the user can re-roll until something is worn or no outfit is new; rejected rounds are kept), the weather and appointments they were curated for, and what the user wore (a suggestion or any other outfit from the wardrobe). History is the past suggestions. The domain enforces the rules for a valid day (one to three distinct, complete outfits per round from active wardrobe items); a curator only proposes ranked candidates. Every clothing item has a required photo, which the image generator gets as a reference image. Images are keyed by the outfit's content, so an outfit seen again reuses its image.

The CLI (run by the OS scheduler for background work) and the web UI are inbound adapters that call use cases such as `CurateDay`, `RenderDayImages`, `CollectImages`, `ChooseOutfit`, `GetDayView` and `GetWardrobeView`. The full design (types, port signatures, use cases, invariants, open questions) is in `docs/architecture.md`; change it there when the design changes. Keep provider-specific details (API clients, prompt formats for the image model, response schemas) inside the adapters.

### Package layout

```
src/outfit_planner/
  domain/          entities, value objects, rule-based curator (stdlib only)
  application/     ports.py (typing.Protocol) and one module per use case
  adapters/
    inbound/       cli/ (with schedule.py: the OS scheduler entries), web/ (Flask app, Jinja templates,
                   static CSS, JS and the font)
    outbound/      persistence/, storage/, weather/, calendar/, imaging/, clock.py, http_fetch.py,
                   later curation/
  config.py        settings file (JSON) parsed into domain settings and adapter settings
                   (`BflSettings`); it sits beside the composition root, so it may import adapters
  bootstrap.py     composition root
tests/             fakes.py (in-memory ports), domain/, application/, adapters/, ui/ (browser tests)
```

## Commands

The project is a uv project. Update this section if the commands change.

- Install dependencies: `uv sync`
- Run all tests: `uv run pytest`
- Run a single test: `uv run pytest tests/path/test_file.py::test_name`
- Run only the browser tests of the web UI: `uv run pytest -m ui`; leave them out with `uv run pytest -m "not ui"`. They live in `tests/ui/`, start `outfit-planner serve` on a temporary data folder and drive it with Playwright's Chromium (`uv run playwright install chromium`), or with the one at `/opt/pw-browsers/chromium`. With neither, they skip.
- Lint / format: `uv run ruff check .` and `uv run ruff format .`
- Type check: `uv run pyright`
- Run the app: `uv run outfit-planner --help`

CI (`.github/workflows/ci.yml`, GitHub Actions) runs the lint, format check, type check and all tests, browser tests included, on every pull request and on pushes to `main`. Keep it in step with this list.
