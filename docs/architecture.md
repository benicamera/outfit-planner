# Architecture

Status: the domain, the application layer and the first adapters are implemented in `src/outfit_planner/`. A command line (`outfit-planner`) drives the app, with JSON files for storage and Open-Meteo for the weather. The BFL FLUX.2 [pro] image generator exists (`adapters/outbound/imaging/bfl_flux.py`), but no file-backed image store does and nothing wires the generator in yet, so the CLI renders no images. The calendar adapter does not exist yet, so the CLI curates without appointments. Product and stack decisions are in section 8. The web framework is deliberately not decided yet; nothing in the domain or application layer depends on it.

## 1. What the system touches

| System | Direction | Nature | Owner of the state |
| --- | --- | --- | --- |
| Clothing collection | read/write | user-maintained, changes rarely | wardrobe repository |
| Item photos | read/write | one required photo per item, bytes | item photo store |
| Daily suggestions, re-rolls, what was worn | read/write | one record per day | suggestion repository |
| Weather | read | external, can fail | none (snapshotted into the suggestion) |
| Appointments | read | external or manual, can fail | none (snapshotted into the suggestion) |
| Curation (picking outfits) | compute | rules now, maybe an LLM later | none (pure function of its input) |
| Image generation (FLUX, …) | compute | external, slow (seconds), costs money, can fail | none |
| Generated images | read/write | bytes, reusable across days | image store |
| Time | read | "today" in the user's time zone | clock |

Triggers: a daily scheduler ("every day there are three outfits") and the web UI (user opens today, asks for three new outfits, picks an outfit or records another one, edits the wardrobe).

## 2. Two shapes considered

### Shape A: one pipeline use case

`GetTodaysOutfits` loads wardrobe, history, weather and appointments, calls a domain curate function, calls the image generator for each outfit, saves the outfits, and returns them. A separate `OutfitHistoryRepository` records the outfit the user chooses.

Problems:
- **Two owners for one fact.** The offered outfits live in the suggestions store and the chosen outfit in a second history store. They can disagree, and the "offered but not chosen" signal (useful for taste) is in neither.
- **Curation and rendering are fused.** The request blocks for several image generations; one failed render fails the whole day or leaves a half-saved state.
- **Curation can't be swapped.** Moving from rules to an LLM means editing the use case, and nothing stops an LLM from inventing items that aren't in the wardrobe.
- **Images are regenerated** every time the same outfit comes up again.

### Shape B (chosen): a day aggregate, a curator port, images keyed by content

- `DailySuggestion` is the **only** record of what was offered on a day (every round, re-rolls included), the context it was curated in, and what the user wore. History is "past `DailySuggestion`s"; there is no separate history store.
- Curation sits behind an `OutfitCurator` port that only **proposes ranked candidates**. The domain decides what counts as a valid day (exactly three distinct outfits, built only from active wardrobe items, each complete). A rule-based curator (pure, in the domain) and a future LLM curator (an adapter) plug in the same way, and a candidate that names a missing item is dropped.
- Images are **content-addressed** by an `OutfitKey` (the outfit's item ids and revisions). The image store owns them; `DailySuggestion` stores no image state. The same outfit on a different day reuses its image, and editing an item changes the key, so a stale image is never shown.
- Curating a day and rendering its images are **two idempotent use cases**. A failed render leaves that outfit without an image until a retry; the day itself is already saved.

Shape B wins on the three criteria: each piece of state has one owner (suggestions → suggestion repo, generated images → image store, item photos → item photo store, items → wardrobe repo); each task has one way to do it (one path to create a day, one to render, one to choose); and callers know least (the UI never sees provider URLs, prompts or how curation works).

## 3. Overview

```mermaid
flowchart LR
    subgraph inbound["Inbound adapters"]
        cli["CLI"]
        web["Web UI<br/>(framework not decided)"]
        scheduler["Daily scheduler"]
    end

    subgraph app["Application: use cases"]
        curate["CurateDay"]
        reroll["RerollDay"]
        render["RenderDayImages"]
        choose["ChooseOutfit"]
        worn["RecordWornOutfit"]
        wardrobeuc["Add / Revise / Retire item"]
        getimg["GetOutfitImage"]
    end

    subgraph domain["Domain (standard library only)"]
        suggestion["DailySuggestion<br/>rounds, context, worn"]
        outfit["Outfit, OutfitKey"]
        item["ClothingItem"]
        curator["RuleBasedCurator"]
    end

    subgraph ports["Outbound ports"]
        pWardrobe(["WardrobeRepository"])
        pSuggestion(["SuggestionRepository"])
        pWeather(["WeatherProvider"])
        pCalendar(["AppointmentSource"])
        pCurator(["OutfitCurator"])
        pGen(["OutfitImageGenerator"])
        pImages(["ImageStore"])
        pPhotos(["ItemPhotoStore"])
        pClock(["Clock"])
    end

    subgraph outbound["Outbound adapters"]
        db["JSON files"]
        meteo["Open-Meteo"]
        ics["ICS feed"]
        bfl["BFL FLUX.2 pro"]
        files["File / object storage"]
        sysclock["System clock + time zone"]
    end

    cli --> curate & reroll & choose & worn & wardrobeuc
    web --> curate & reroll & render & choose & worn & wardrobeuc & getimg
    scheduler --> curate & render

    app --> domain
    app --> ports

    curator -. implements .-> pCurator
    db -. implements .-> pWardrobe & pSuggestion
    meteo -. implements .-> pWeather
    ics -. implements .-> pCalendar
    bfl -. implements .-> pGen
    files -. implements .-> pImages & pPhotos
    sysclock -. implements .-> pClock
```

Solid arrows are calls, dotted arrows mean "implements". Dependencies point inward: adapters know the ports and use cases, use cases know the domain and the ports, and the domain knows nothing outside the standard library. The rule-based curator lives in the domain and satisfies the curator port as is; a later LLM curator would be an outbound adapter behind the same port. A composition root (`bootstrap.py`) builds the adapters and wires them into the use cases.

## 4. Domain (`outfit_planner.domain`, standard library only)

All domain objects are immutable values; changes return a new object.

**ClothingItem**: one piece of the user's collection.

| Field | Meaning |
| --- | --- |
| id | stable identifier |
| revision | increases on every edit, a new photo included; part of the outfit key |
| name, description | free text, used by curators and image prompts |
| category | top, bottom, one-piece, outerwear, shoes or accessory |
| colors | list of colour names |
| warmth | 1 (very light) to 5 (very warm) |
| waterproof | yes / no |
| dress codes | which of sport, casual, smart casual, business, formal it suits |
| photo | required reference to the item's photo (the hash of its bytes; the photo store holds the bytes) |
| retired | retired items are never deleted, because past days refer to them |
| wash | optional wash cycle. After this many wears the item goes to the wash and is unavailable for this many days. Items without one, such as shoes and coats, never go to the wash |
| washed on | the day the user last washed the item by hand. It is in the wash from that day for its cycle's days, and its count of wears starts again after it. Washing keeps the revision, so the item's images stay valid |

**Outfit**: the sorted set of item ids, equal by content. It can only be built from items that form a wearable outfit: one top and one bottom, or one one-piece; exactly one pair of shoes; at most one outerwear; any number of accessories; no retired items when suggesting.

**OutfitKey**: a hash over the outfit's item ids and revisions, plus the occasion the image is set in (the dress code the day's appointments ask for, if any) and the hash of the user's photo (if they set one). It addresses the outfit's generated image, so the same outfit in the same scene reuses its image, and an edited item (or new photo), another occasion or a new photo of the user leads to a new one. Without an occasion or a user photo the key is the outfit's alone.

**DailyWeather**: minimum and maximum temperature, precipitation probability, wind speed, short summary.

**Appointment**: title, start, end, optional location, optional dress code (set when the source states it, otherwise inferred by the curator).

**CurationContext**: everything a curator gets for one day: the date, the active wardrobe, the weather and appointments (each may be missing when its source was unavailable), and every earlier day as history. The domain needs every earlier day, because the wash cycles count wears from the first one. Its `available` items are the active items that are not in the wash that day.

**DailySuggestion**: the one record of a day.

| Part | Meaning |
| --- | --- |
| day | the date |
| rounds | every set of three outfits offered that day, oldest first; the last is what the user sees |
| weather, appointments | the context it was curated in; re-rolls reuse it, and it lets taste be learned per context |
| worn | the one fact of what the user wore: set by choosing a suggestion or by recording another outfit |

Its operations:
- **start**: builds the first round from the curator's ranked candidates, keeping the first three that use only active wardrobe items, form valid outfits and are distinct. Fails if there are not three.
- **reroll**: adds a new round the same way, skipping every outfit already offered that day. Refused once something is worn; fails if the wardrobe has no three new outfits left.
- **choose**: sets worn to one of the current three. May be changed during the day.
- **wear**: sets worn to an outfit that was not suggested. May be changed during the day.
- Derived: the current round, the index of the chosen suggestion (if worn is one of them), and the rejected outfits (everything offered except worn). Rounds are never deleted, so rejected outfits stay as a taste signal.

**RuleBasedCurator**: enumerates valid combinations of the available items and yields them best first. It leaves accessories out, because they are optional and no rule scores them. The score has four parts:
- weather fit: the distance between the outfit's warmth and a target warmth, plus a penalty for no waterproof item when rain is 50 % likely or more. The outfit's warmth is the mean warmth of the base layer plus the outerwear's warmth. The target rises one step per 3.5 °C below 24 °C;
- occasion fit: every item suits the strictest dress code of the day (appointments without one are classified by keyword);
- taste, over the last 28 days: for each item, the share of past days the user wore it minus the share of rejected outfits that held it, plus a penalty for an outfit the user rejected before;
- variety: a penalty for items worn in the last few days. An outfit may be suggested again the next day, but it ranks after outfits of unworn items.

Every threshold, weight and keyword above is a field of `CurationSettings`, injected into `RuleBasedCurator`. The defaults are the values above. `config.py` reads and writes the settings from a JSON file, which the composition root loads at startup.

## 5. Application (`outfit_planner.application`)

Ports are `typing.Protocol`s in `application/ports.py`:

| Port | Responsibility |
| --- | --- |
| WardrobeRepository | list active items, load items by id (retired included), save an item |
| SuggestionRepository | load a day, load every day before a date, save a day (one record per day) |
| WeatherProvider | the forecast for a day; fails with "source unavailable" |
| AppointmentSource | the appointments on a day; fails with "source unavailable" |
| OutfitCurator | given a curation context, yield candidate outfits best first |
| OutfitImageGenerator | given the outfit's items with their photos, the day's occasion (a dress code, or none) and the user's photo (or none), return a generated image of the user, or of a model, wearing the outfit in a scene for the occasion; prompt building stays in the adapter |
| ImageStore | get or put a generated image by outfit key |
| UserPhotoStore | the one photo of the user, with the hash of its bytes; setting a new one replaces it |
| ItemPhotoStore | put a photo (returns its hash as the reference) and get it back by reference |
| Clock | today's date in the user's time zone |

Images and photos travel as bytes plus a media type. The user's location and time zone are configuration given to the weather adapter and the clock at the composition root; the domain never sees them.

Use cases, one class each, with their dependencies passed in at construction:

| Use case | Input → output | Behaviour |
| --- | --- | --- |
| CurateDay | date → the day | Idempotent. Returns the saved day if there is one. Otherwise builds the curation context (weather or appointments left empty when their source is unavailable), asks the curator, starts the day, saves. |
| RerollDay | date → the day | Builds the context from the day's saved weather and appointments (no new fetch, so all rounds share one context) plus the current wardrobe and history, asks the curator, re-rolls, saves. |
| RenderDayImages | date → nothing | Idempotent. Derives the day's occasion from its saved appointments (the strictest dress code, as the curator infers it) and loads the user's photo, if any. For each outfit of the current round without an image under its key, loads the items' photos, renders and stores the image. A failed render is logged and left for the next run. |
| ChooseOutfit | date, index → the day | Loads, chooses, saves. |
| RecordWornOutfit | date, item ids → the day | Loads the items, builds the outfit (retired items allowed: it records the past), wears it, saves. No image is rendered for it. |
| AddItem / ReviseItem / RetireItem | item fields (and photo) → item | Adding needs a photo; revising may replace it. The photo is stored first, then the item with its reference, so a failure leaves at most an unused photo. |
| SetUserPhoto | photo → its hash | Sets the photo of the user that outfit images show wearing each outfit. |
| WashItem | item id, date → item | Washes the item by hand on that day. It is in the wash from that day for its cycle's days. An item without a wash cycle cannot be washed. |
| GetOutfitImage | outfit key → image or nothing | For the UI to show an image or a placeholder. |

The view the UI needs for a day (current outfits with their items and keys, the chosen or other worn outfit, weather, appointments) is assembled from the day plus the wardrobe. If that becomes repetitive, add a read-only GetDayView use case rather than putting the joining in the routes.

## 6. Adapters and composition root

```
src/outfit_planner/
  domain/            wardrobe.py outfit.py context.py suggestion.py curation.py errors.py
  application/       ports.py curate_day.py reroll_day.py render_day_images.py wear.py wardrobe.py
  adapters/
    inbound/
      cli/           the `outfit-planner` command: today, reroll, choose, wore, weather, items, add, retire, wash, me
      web/           routes: today, re-roll, choose, record worn outfit, wardrobe CRUD with photo upload, image and photo by key
      scheduler/     daily job: CurateDay(today) then RenderDayImages(today)
    outbound/
      persistence/   WardrobeRepository, SuggestionRepository as JSON files (wardrobe.json, days/YYYY-MM-DD.json)
      weather/       Open-Meteo WeatherProvider; NoWeather when no location is set
      calendar/      ICS-feed AppointmentSource; NoCalendar until it exists
      imaging/       BFL FLUX.2 OutfitImageGenerator and its BflSettings (prompt template, scenes, API client; bfl_flux.py)
      storage/       ItemPhotoStore and UserPhotoStore as files (photos/, user/: <sha256>.<ext>); later the ImageStore
      curation/      later: an LLM-backed OutfitCurator
      clock.py       SystemClock: today in the configured time zone
  config.py          the JSON settings file: parse into Settings (CurationSettings, Location, BflSettings), write back; like the composition root, it may import adapter settings
  bootstrap.py       composition root: reads settings.json in the data folder, builds adapters, wires use cases
tests/
  fakes.py           in-memory implementation of every port
  domain/ application/ adapters/
```

Flows:
- **Daily job** (shortly before the user's morning, in their time zone): `CurateDay`, then `RenderDayImages`.
- **User opens today**: the route calls `CurateDay`, which is a fast read on a normal day and curates if the job did not run. It returns the day immediately and starts `RenderDayImages` in the background if images are missing. Images are fetched by `OutfitKey`; the UI shows a placeholder until one exists.
- **User wants three new outfits**: `RerollDay`, then `RenderDayImages` in the background. Refused once something is worn.
- **User picks an outfit**: `ChooseOutfit`. **User wore something else**: `RecordWornOutfit`. Either way, tomorrow's `CurateDay` sees `worn` and `rejected` through the suggestion repository.

## 7. Invariants and where they are enforced

| Invariant | Enforced by |
| --- | --- |
| Each round has exactly three distinct, valid outfits | `DailySuggestion.start` / `reroll` |
| A re-roll offers no outfit already offered that day | `DailySuggestion.reroll` |
| No re-roll after something is worn | `DailySuggestion.reroll` |
| At most one worn outfit per day | `DailySuggestion.worn` is the single field |
| Suggested outfits use only active items in the collection | `start` / `reroll` resolve candidate ids against `ctx.available` |
| No suggested outfit holds an item that is in the wash | `ctx.available` leaves out items in the wash, derived from the worn history |
| Every item has a photo | `ClothingItem.photo` is required; `AddItem` needs one |
| An outfit is wearable (top+bottom or one-piece, shoes, ≤1 outerwear) | `Outfit.compose` |
| One suggestion per day | `SuggestionRepository.save` upserts by day; `CurateDay` returns the existing one |
| An image matches the items (and photos) it shows | `OutfitKey` includes item revisions; a new photo bumps the revision |
| An image matches the scene and the person it shows | `OutfitKey` includes the day's occasion and the hash of the user's photo |
| History stays readable after an item is removed | items are retired, never deleted |

## 8. Decisions

- **Single user** (decided 2026-12-17). There is no `UserId` in the domain, the ports or the stored data. The user's location and time zone are app configuration. Supporting several users later would mean adding a `UserId` to every port and to `DailySuggestion`, plus a data migration.
- **Rule-based curation first** (decided 2026-12-17). `RuleBasedCurator` in the domain is the only curator for now. An LLM curator may come later as an adapter in `adapters/outbound/curation/`, implementing the same `OutfitCurator` port, with no change to the use cases.
- **Re-roll, keeping rejected outfits** (decided 2026-12-17). The user can ask for three new outfits until something is worn that day. Each re-roll adds a round; earlier rounds are kept and count against those outfits when learning taste.
- **Record outfits worn outside the suggestions** (decided 2026-12-17). The user can record any valid outfit from the wardrobe as what they wore. It replaces the chosen suggestion as the day's taste and variety signal.
- **Outfit images show the day's occasion and, if set, the user** (decided 2026-12-18). The scene of an outfit image follows the day's appointments, but only through the dress code the domain infers from them (no appointments: a neutral studio). Appointment titles and places never leave the app, so nothing private from the calendar goes to the image provider, and an outfit's image is reused across days with the same occasion. The user may set one photo of themselves; it becomes the first reference image, so the outfit is shown on them. Both are part of the image key.
- **Item photos are required** (decided 2026-12-17). Every item has a photo, and the image adapter passes the photos to the model as reference images, so the generated outfit looks like the user's own clothes. This rules out text-only image models for the generator adapter.
- **The curator suggests no accessories** (decided 2026-12-17). `RuleBasedCurator` builds its combinations without accessories, because no rule scores them and each accessory would multiply the number of combinations. The user can still record an outfit with accessories as what they wore.
- **Curator settings in a file** (decided 2026-12-17). The curator's thresholds, weights and dress-code keywords are `CurationSettings`, injected at the composition root and read from a JSON settings file. JSON, because the standard library can both read and write it. Keyword lists in the file replace the default table whole, so a saved file loads back unchanged.
- **Outfits may be worn on several days** (decided 2026-12-17). The curator no longer drops yesterday's outfit. The variety penalty ranks repeated items lower, and its weight is a setting.
- **Wash cycles per item** (decided 2026-12-17). Each item can set how many wears it takes before washing and how many days the wash takes. Every n-th wear sends the item to the wash for the days after that wear, and the curator does not suggest it until it is back. The state is derived from the worn history, not stored, so changing the day's choice never leaves a wrong counter. Recording an outfit that was worn still accepts items in the wash. The user can also wash an item by hand. That is the one wash fact the history cannot hold, so the item stores the day of its last hand wash.

### Stack (decided 2026-12-17)

- **Tooling:** uv, pytest, ruff, pyright. Commands are in `AGENTS.md`.
- **Weather: Open-Meteo.** No key. The adapter is configured with the user's coordinates and time zone and maps the daily forecast (min/max temperature, precipitation probability, wind, weather code) to `DailyWeather`.
- **Appointments: ICS feed URL.** The adapter fetches the private iCal link, expands recurring events, and returns the day's events in the user's time zone. `dress_code` is `None` unless the event text marks it; the curator infers it otherwise.
- **Outfit images: Black Forest Labs API, FLUX.2 [pro].** `POST /v1/flux-2-pro` on `https://api.bfl.ai` (or a regional endpoint) with the key in the `x-key` header. FLUX.2 [pro] accepts up to 8 reference images through the API (`input_image`, `input_image_2` … `input_image_8`; the playground allows more for [max]). The adapter sends the user's photo, when there is one, as image 1 and the item photos after it, base64-encoded, base layer first and accessories last. BFL bills input megapixels, so each photo is first shrunk with OpenCV to `reference_max_pixels` (1 MP by default; a photo within it that is already a JPEG or PNG goes unchanged, anything else is re-encoded as JPEG, turned upright by its EXIF orientation, with transparency laid on white). The request also carries `safety_tolerance` (2 by default, at most 5) and a `seed` derived from the rest of the request, so a retry of the same outfit renders the same way. The cost, input and output megapixels the submission reports are logged. The prompt names the person from image 1 (or one adult), the scene for the day's occasion, and each item by its category and name with the number of its reference image; colours and descriptions are left out, because the photos show them. If an outfit has more items than reference slots, the accessories past the limit are named in text only. The API runs asynchronously: the submission answers a `polling_url` (the docs require polling that URL, not a fixed one), which answers `Pending`, `Reasoning` or `Generating` until `Ready` with a `result.sample` URL on a `delivery.*.bfl.ai` host that expires after ten minutes; `Error`, `Request Moderated`, `Content Moderated`, `Task not found` and `No Card Generated` end the task without an image. FLUX.2 [pro] rewrites (upsamples) the prompt by default; the adapter turns that off (`disable_pup`), since the task is plain, unless `prompt_upsampling` is set. The adapter polls with a growing interval (0.5 s, ×1.5, at most 5 s, 120 s in all), waits out rate limits and server errors while polling (for as long as a `Retry-After` header asks, at most 60 s), and downloads the image at once; the key is sent only to BFL hosts over HTTPS (plain HTTP only to this machine, for a local stand-in), never to the sample URL, and a redirect to any other host loses it. Any failure is `ImageGenerationFailed`, which `RenderDayImages` leaves for the next run. Output is 768×1024 JPEG by default (width and height multiples of 16, at most 4 MP). The endpoint, model, number of reference images, size, format, prompt upsampling, timeouts, poll intervals and the scene for each dress code are `BflSettings`, read from the `imaging` section of `settings.json`; what the API fixes (its statuses, the 8-image and 4 MP limits) stays in code. Nothing outside the adapter sees BFL URLs. The API key is a secret given to the composition root, never stored in the repository. Sources: the API's OpenAPI schema (`https://api.bfl.ai/openapi.json`, `Flux2Inputs` and `StatusResponse`) and docs.bfl.ai (integration guide, errors, FLUX.2 image editing), checked 2026-12-17.
- **JSON files and a command line first** (decided 2026-12-17). The user drives the app from a terminal with `outfit-planner`, an argparse CLI. The data lives in one folder, `$OUTFIT_PLANNER_HOME` or `~/.outfit-planner`: `settings.json`, `wardrobe.json` (one object keyed by item id), `days/YYYY-MM-DD.json` (one file per day), `photos/<sha256>.<ext>` and `user/<sha256>.<ext>` (the user's own photo, set with `outfit-planner me`). JSON, because the standard library reads and writes it and a single user needs no database server. Each write replaces a whole file at once, so a crash never leaves half a file. A `location` section in `settings.json` turns on the Open-Meteo forecast and sets the time zone of today. Appointments are unavailable until the ICS adapter exists, so the CLI curates without them. Images are not rendered from the CLI yet: the image generator exists, but no file-backed image store does.
- **Not decided yet, on purpose:** the web framework. The domain, the application layer and the outbound adapters above can be built and tested first with the in-memory fakes in `tests/fakes.py`.
