# AGENTS.md

Instructions for AI coding agents working in this repository. `CLAUDE.md` imports this file, so keep shared guidance here.

## Project

`outfit-planner` is a Python web app. Every day it curates **three outfits** for the user, composed only from the user's **clothing collection** (wardrobe). Curation takes into account:

- the user's **previously chosen outfits** (their taste),
- the day's **weather**,
- the user's **appointments** (the occasions the outfit must suit).

Each curated outfit is **visualized with an image-generation model** (e.g. FLUX). The outfit the user picks is recorded and feeds future curation.

The app is **single-user**: no user ids in the domain, ports or data; the user's location and time zone are configuration. Curation is **rule-based** (a pure `RuleBasedCurator` in the domain); an LLM curator may be added later as an adapter behind the same port.

Stack decisions so far:

| Concern | Choice |
| --- | --- |
| Tooling | uv (Python, dependencies, lockfile), pytest, ruff (lint + format), pyright |
| Weather | Open-Meteo (no API key) |
| Appointments | a private ICS feed URL (works for Google, Outlook, iCloud) |
| Outfit images | Black Forest Labs API, FLUX.2 [pro], with the item photos as reference images, shrunk with OpenCV (`opencv-python-headless`) |
| UI | CLI (argparse); the web framework is still undecided |
| Database | JSON files in a data folder (`wardrobe.json`, `days/`, `photos/`, `user/`), chosen for the CLI |

The domain and application layers are tested with the in-memory fakes in `tests/fakes.py`. The adapters so far are the CLI, file storage (JSON files and photos), the Open-Meteo weather, the system clock and the BFL FLUX.2 [pro] image generator (`adapters/outbound/imaging/bfl_flux.py`, tested against a local fake of the API in `tests/adapters/fake_bfl.py`). Its settings are the `imaging` section of `settings.json`; the BFL API key is a secret and stays out of it. The calendar adapter and a file-backed image store do not exist yet, and the image generator is not wired into the composition root. Do not assume the web framework: ask, or record the decision here once it is made.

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

Past outfits are not a separate store: each day's `DailySuggestion` records every round of three offered outfits (the user can re-roll until something is worn; rejected rounds are kept as a taste signal), the weather and appointments they were curated for, and what the user wore (a suggestion or any other outfit from the wardrobe). History is the past suggestions. The domain enforces the rules for a valid day (three distinct, complete outfits from active wardrobe items); a curator only proposes ranked candidates. Every clothing item has a required photo, which the image generator gets as a reference image. Images are keyed by the outfit's content, so an outfit seen again reuses its image.

The web UI/API and a daily scheduler are inbound adapters that call use cases such as `CurateDay`, `RenderDayImages` and `ChooseOutfit`. The full design (types, port signatures, use cases, invariants, open questions) is in `docs/architecture.md`; change it there when the design changes. Keep provider-specific details (API clients, prompt formats for the image model, response schemas) inside the adapters.

### Package layout

```
src/outfit_planner/
  domain/          entities, value objects, rule-based curator (stdlib only)
  application/     ports.py (typing.Protocol) and one module per use case
  adapters/
    inbound/       cli/, later web/ and scheduler/
    outbound/      persistence/, storage/, weather/, calendar/, imaging/, clock.py, later curation/
  config.py        settings file (JSON) parsed into domain settings and adapter settings
                   (`BflSettings`); it sits beside the composition root, so it may import adapters
  bootstrap.py     composition root
tests/             fakes.py (in-memory ports), domain/, application/, adapters/
```

## Commands

The project is a uv project. Update this section if the commands change.

- Install dependencies: `uv sync`
- Run all tests: `uv run pytest`
- Run a single test: `uv run pytest tests/path/test_file.py::test_name`
- Lint / format: `uv run ruff check .` and `uv run ruff format .`
- Type check: `uv run pyright`
- Run the app: `uv run outfit-planner --help`
