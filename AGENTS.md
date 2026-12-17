# AGENTS.md

Instructions for AI coding agents working in this repository. `CLAUDE.md` imports this file, so keep shared guidance here.

## Project

`outfit-planner` is a Python web app. Every day it curates **three outfits** for the user, composed only from the user's **clothing collection** (wardrobe). Curation takes into account:

- the user's **previously chosen outfits** (their taste),
- the day's **weather**,
- the user's **appointments** (the occasions the outfit must suit).

Each curated outfit is **visualized with an image-generation model** (e.g. FLUX). The outfit the user picks is recorded and feeds future curation.

The repository is at the very start: no source code, dependencies, or tooling exist yet. The web framework, package manager, database, test runner, weather/calendar sources, image-generation provider, and the curation approach itself (rules, scoring, an LLM, …) have not been chosen. Do not assume them; ask, or record the decision here once it is made.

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

The concrete package layout is not fixed yet. When creating the first code, establish it (for example `domain/`, `application/`, `adapters/inbound/`, `adapters/outbound/`) and document the chosen layout here.

## Commands

None yet. When tooling is added, record here how to install dependencies, run the app, run all tests, run a single test, and lint/format.
