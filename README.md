# outfit-planner

A web app that suggests what to wear. Every day it curates three outfits for you from your own clothing collection, and shows each one as an AI-generated image.

> **Status:** early development. You can use the app from a terminal or from a web page on your own machine. Outfit images are drawn with FLUX.2 [pro] once you give the app a BFL API key. Appointments are not read yet.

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
- Command line: argparse
- Storage: JSON files in a data folder
- Weather: [Open-Meteo](https://open-meteo.com)
- Web UI: Flask with Jinja templates
- Tooling: uv, pytest, Playwright (browser tests), ruff, pyright

## Getting started

Install [uv](https://docs.astral.sh/uv/), then:

```bash
uv sync
uv run pytest
```

## Usage

The `outfit-planner` command keeps your data in `~/.outfit-planner`. To use another folder, set `OUTFIT_PLANNER_HOME` or pass `--data-dir`.

Add each item with a photo, then ask for the day's outfits:

```bash
uv run outfit-planner add "blue jeans" --category bottom --warmth 3 --dress-code casual --photo jeans.jpg
uv run outfit-planner items
uv run outfit-planner today
uv run outfit-planner choose 2
```

`today` curates the day once and shows the same three outfits after that. `reroll` offers three new outfits until you choose one. `wore ITEM...` records an outfit that was not suggested. Name an item by its id or by a prefix that only it has, as `items` shows. Run `uv run outfit-planner --help` to see every command.

To use the app in a browser, start the web UI and open http://127.0.0.1:8000:

```bash
uv run outfit-planner serve
```

It runs until you stop it (Ctrl+C) and answers only on this machine. `--host` and `--port` change that; the app has no login, so bind it to another address only on a network you trust.

To get the weather, put your location in `settings.json` in the data folder:

```json
{
  "location": {"latitude": 52.52, "longitude": 13.41, "timezone": "Europe/Berlin"}
}
```

The time zone also decides which day is today. Without a location, the outfits are curated without the weather. Appointments are not read yet.

## License

[MIT](LICENSE)
