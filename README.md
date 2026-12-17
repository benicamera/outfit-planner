# outfit-planner

A web app that suggests what to wear. Every day it curates three outfits for you from your own clothing collection, and shows each one as an AI-generated image.

> **Status:** early development — the curation logic is implemented and tested; there is no web UI or real weather, calendar or image integration yet.

## How it works

- **Your wardrobe:** you keep a collection of your clothes in the app; every outfit is put together from it.
- **Three outfits a day:** each day the app curates three outfit suggestions, taking into account:
  - **the weather** for the day,
  - **your appointments**, so the outfit fits the occasion,
  - **the outfits you chose before**, so suggestions learn your taste.
- **See before you wear:** each outfit is visualized with an image-generation model (such as FLUX), so you can see the combination instead of imagining it.
- **Pick one:** the outfit you choose is remembered and shapes future suggestions.

## Architecture

The app follows **hexagonal architecture** (ports and adapters): the domain and use cases are plain Python with no framework dependencies, and the web framework, database, and other infrastructure plug in as adapters at the edges. This keeps the business logic easy to test and the infrastructure swappable: the weather service, calendar, and image-generation model are each behind an interface, so any of them can be replaced without touching the curation logic.

## Tech stack

- Python
- Outfit images: an image-generation model such as FLUX
- Tooling: uv, pytest, ruff
- Web framework, database, weather and calendar sources: _to be decided_

## Getting started

```bash
uv sync
uv run pytest
```

## License

[MIT](LICENSE)
