# outfit-planner

A web app that suggests what to wear. Every day it curates three outfits for you from your own clothing collection, and shows each one as an AI-generated image.

> **Status:** early development. You can use the app from a terminal or from a web page on your own machine. Outfit images are drawn with FLUX.2 [pro] once you give the app a BFL API key, or on your own photo with FLUX virtual try-on once you set one. Appointments come from your calendar once you give the app its private ICS link.

## Showcase

Give the app one photo of you, and it shows the day's outfits on you.

| Your photo | Virtual try-on | Studio picture |
| --- | --- | --- |
| <img src="docs/showcase/your-photo.jpg" width="260" alt="A full-body photo of a person in a hallway, wearing a navy polo, light jeans and white socks"> | <img src="docs/showcase/try-on.webp" width="260" alt="The day page: the same person in the same hallway, now also wearing a red and black winter jacket, blue jeans and beige sneakers"> | <img src="docs/showcase/studio.webp" width="260" alt="The day page: the same person in a grey photo studio, wearing the winter jacket, light jeans and running shoes"> |
| The photo you set once | Keeps your pose and background | Drawn in a neutral studio, with try-on turned off |

## How it works

- **Your wardrobe:** you keep a collection of your clothes in the app; every outfit is put together from it.
- **Three outfits a day:** each day the app curates three outfit suggestions (or the one or two a small wardrobe makes, with a note on what to add), taking into account:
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
- Appointments: your calendar's private ICS feed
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
uv run outfit-planner add "blue jeans" --category bottom --warmth 3 --dress-code casual smart-casual --photo jeans.jpg
uv run outfit-planner items
uv run outfit-planner today
uv run outfit-planner choose 2
```

`today` curates the day once and shows the same outfits after that. `reroll` offers up to three new outfits until you choose one or have seen every outfit your wardrobe makes. `wore ITEM...` records an outfit that was not suggested. `undo choice` forgets what you wore, and `undo reroll` brings back the outfits shown before the last re-roll; the web UI offers the same as an Undo button in the notice after each action. `edit ITEM` changes an item (only what its options name, a new `--photo` included), `retire ITEM` stops suggesting it, and `unretire ITEM` brings it back; `items --retired` lists the retired items. Name an item by its name (in any case), its id or a prefix of the id that only it has, as `items` shows. Run `uv run outfit-planner --help` to see every command.

To see the outfits on yourself, give the app a photo of you:

```bash
uv run outfit-planner me me.jpg
```

FLUX virtual try-on then draws each new outfit on that photo and keeps your face, pose and background. A full-body photo in plain, close-fitting clothes works best. To get studio pictures of you instead, turn off "Try outfits on your own photo" in Settings. Both send your photo to Black Forest Labs.

To use the app in a browser, start the web UI and open http://127.0.0.1:8000:

```bash
uv run outfit-planner serve
```

It runs until you stop it (Ctrl+C) and answers only on this machine, without a password. `--host` and `--port` change that. An address that other devices can reach, such as `--host 0.0.0.0`, needs a password: set `OUTFIT_PLANNER_PASSWORD` or write it to the file `password` in the data folder, and each browser then signs in with it. The app answers requests that name this machine by an IP address or `localhost`; to open it by a host name such as `pi.local`, add `--allow-host pi.local`. The password crosses the network unencrypted, so open the app to other devices only on a network you trust.

The first time the web UI opens on a new data folder, it asks for your city, offers to take a BFL API key for the outfit pictures, and then asks for your first clothes. The Settings page can find your city again by its name. Without the web UI, put your location in `settings.json` in the data folder to get the weather:

```json
{
  "location": {"latitude": 52.52, "longitude": 13.41, "timezone": "Europe/Berlin"}
}
```

The time zone also decides which day is today. Without a location, the outfits are curated without the weather.

To fit the outfits to your appointments, give the app your calendar's private ICS link. Google Calendar calls it the secret address in iCal format. Outlook and iCloud give you one when you publish or share a calendar. A `webcal://` link works too.

Anyone who has the link can read your calendar, so it does not go in `settings.json`. Do one of these:

- Set the environment variable `OUTFIT_PLANNER_CALENDAR_URL` to the link.
- Write the link to the file `calendar_url` in the data folder, and make the file readable only by you. Scheduled runs do not see your shell's environment, so they need the file.

The app reads the day's events in your location's time zone, or in this machine's local time without a location. To set the dress code of an event, add a line such as `Dress code: smart casual` to its description. Otherwise the app guesses the dress code from words in the title. Without a link, or when the feed cannot be read, the outfits are curated without appointments.

## License

[MIT](LICENSE)
