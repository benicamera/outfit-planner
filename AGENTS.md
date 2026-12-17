# AGENTS.md

Instructions for AI coding agents working in this repository. `CLAUDE.md` imports this file, so keep shared guidance here.

## Project

`outfit-planner` is a Python web app. Every day it curates **three outfits** for the user, composed only from the user's **clothing collection** (wardrobe). Curation takes into account:

- the user's **previously chosen outfits** (their taste),
- the day's **weather**,
- the user's **appointments** (the occasions the outfit must suit).

Each curated outfit is **visualized with an image-generation model** (e.g. FLUX). The outfit the user picks is recorded and feeds future curation.

The business logic (domain, use cases, ports) exists, with in-memory adapters only. The web framework, database, weather/calendar sources and image-generation provider have not been chosen. Do not assume them; ask, or record the decision here once it is made.

### Decisions made

- **Tooling:** Python 3.12+, uv, pytest, ruff.
- **Curation is hybrid:** a deterministic domain pipeline builds a shortlist and an `OutfitRanker` port reorders it. The default `ScoreRanker` trusts the domain score; an LLM ranker can be plugged in later. The domain still guarantees validity, rule-abiding outfits first, and diversity, whatever the ranker returns.
- **Clothing items have structured attributes:** category, warmth 1-5, formality (`Formality`, 1-5, also used as an appointment's dress code), waterproof, colours, tags.
- **History stores only the chosen outfit per day** (`ChosenOutfit`, by item ids). The outfits shown but not picked are not a taste signal. A day's suggestions are stored separately (`SuggestionRepository`), so they are curated and rendered once per day and a choice can be checked against them.

### Curation algorithm

Implemented in `domain/curation/` and `application/curate_daily_outfits.py`:

1. **Generate** every valid outfit: (top + bottom | one-piece) x shoes x (no outer layer | one). Accessories are not combined yet.
2. **Hard rules** (`rules.py`): outfit warmth within 2.5 steps of the day's target (derived from the felt temperature); a waterproof outer layer when rain is likely (>= 50 %); indoor items at least as formal as the strictest appointment. Violations are recorded, not dropped: if the wardrobe has nothing better, the outfit is still offered with its `compromises`.
3. **Score** (`scoring.py`), 0..1: a weighted mean of weather fit (0.35), occasion fit (0.25, penalises overdressing), colour harmony (0.15, by number of non-neutral colours) and taste (0.25), then multiplied by `1 - 0.5 x staleness`.
4. **Taste** (`taste.py`): recency-weighted (30-day half-life) preference for items and item pairs from chosen outfits. **Staleness**: garments worn in the last 7 days and the identical outfit in the last 14; shoes and coats don't count.
5. **Shortlist** (`curator.py`): 20 best, rule-abiding first, each garment in at most 3 candidates.
6. **Rank** through the `OutfitRanker` port; it may only return shortlist outfits. Dropped ones remain as fallback.
7. **Select** 3 (`selection.py`): rule-abiding first, any two sharing at most 1 item, relaxed only if needed.
8. **Render** each through `OutfitImageGenerator`; a failed render keeps the suggestion without an image.

The search is exhaustive: about 1 s for a 70-item wardrobe (~42k candidates). That is fine for one run per day; prune per item first if it becomes a problem.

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
| Clothing collection | wardrobe repository | database, in-memory fake |
| Past chosen outfits | outfit history repository | database, in-memory fake |
| Weather | weather provider | a weather API |
| Appointments | calendar / appointment source | a calendar API, manual entry |
| Outfit images | outfit image generator | FLUX or another image model |

The web UI/API is an inbound adapter that calls use cases such as "get today's outfits" and "choose an outfit". These names are illustrative; the actual ports and use cases are defined when the code is written. Keep provider-specific details (API clients, prompt formats for the image model, response schemas) inside the adapters.

### Package layout

```
src/outfit_planner/
  domain/                 entities and value objects (wardrobe, outfit, weather, appointments,
                          history, suggestions); standard library only
    curation/             the curation pipeline: context, generation, rules, scoring, taste,
                          curator (shortlist), selection
  application/            use cases (curate_daily_outfits, choose_outfit, manage_wardrobe),
                          ports.py (all outbound ports as typing.Protocol), errors.py
  adapters/
    inbound/              HTTP/CLI; none yet
    outbound/             in_memory.py (fakes for tests/dev), score_ranker.py, system_clock.py
  composition.py          composition root; build_in_memory_app() for now
tests/                    domain/, application/, test_architecture.py (enforces the dependency rule)
```

## Commands

- Install dependencies: `uv sync`
- Run all tests: `uv run pytest`
- Run a single test: `uv run pytest tests/domain/test_taste.py::test_recent_choices_count_more_than_old_ones`
- Lint: `uv run ruff check .`
- Format: `uv run ruff format .`
- Run the app: no inbound adapter exists yet.
