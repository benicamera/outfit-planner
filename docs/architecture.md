# Architecture

Status: the domain, the application layer and the first adapters are implemented in `src/outfit_planner/`. A command line (`outfit-planner`) drives the app, with JSON files for storage and Open-Meteo for the weather. The CLI also renders outfit images with BFL (`adapters/outbound/imaging/bfl_flux.py`), with FLUX virtual try-on on the user's photo once they set one and with FLUX.2 [pro] otherwise: `render` starts them, `collect` stores the finished ones, and the operating system's scheduler runs both (`outfit-planner schedule` prints the entries). Appointments come from the calendar's private ICS feed (`adapters/outbound/calendar/ics_feed.py`) once its URL is set. A web UI (Flask with Jinja templates, `adapters/inbound/web/`) shows the day's outfits and the wardrobe; `outfit-planner serve` starts it on demand. Product and stack decisions are in section 8.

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

Triggers: a daily scheduler ("every day there are three outfits", or as many as the wardrobe makes) and the web UI (user opens today, asks for new outfits, picks an outfit or records another one, edits the wardrobe).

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
- Curation sits behind an `OutfitCurator` port that only **proposes ranked candidates**. The domain decides what counts as a valid day (one to three distinct outfits per round, as many as the wardrobe makes up to three, built only from active wardrobe items, each complete). A rule-based curator (pure, in the domain) and a future LLM curator (an adapter) plug in the same way, and a candidate that names a missing item is dropped.
- Images are **content-addressed** by an `OutfitKey` (the outfit's item ids and revisions). The image store owns them; `DailySuggestion` stores no image state. The same outfit on a different day reuses its image, and editing an item changes the key, so a stale image is never shown.
- Curating a day and rendering its images are **two idempotent use cases**. A failed render leaves that outfit without an image until a retry; the day itself is already saved.

Shape B wins on the three criteria: each piece of state has one owner (suggestions → suggestion repo, generated images → image store, item photos → item photo store, items → wardrobe repo); each task has one way to do it (one path to create a day, one to render, one to choose); and callers know least (the UI never sees provider URLs, prompts or how curation works).

## 3. Overview

```mermaid
flowchart LR
    subgraph inbound["Inbound adapters"]
        cli["CLI"]
        web["Web UI<br/>(Flask, on demand)"]
        scheduler["OS scheduler<br/>(cron, Task Scheduler)"]
    end

    subgraph app["Application: use cases"]
        curate["CurateDay"]
        reroll["RerollDay"]
        render["RenderDayImages"]
        collect["CollectImages"]
        choose["ChooseOutfit"]
        worn["RecordWornOutfit"]
        wardrobeuc["Add / Revise / Retire item"]
        getimg["GetOutfitImage"]
        views["GetDayView, GetWardrobeView"]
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
        pJobs(["Renders"])
        pPhotos(["ItemPhotoStore"])
        pClock(["Clock"])
    end

    subgraph outbound["Outbound adapters"]
        db["JSON files"]
        meteo["Open-Meteo"]
        ics["ICS feed"]
        bfl["BFL FLUX.2 pro, FLUX virtual try-on"]
        files["File / object storage"]
        sysclock["System clock + time zone"]
    end

    cli --> curate & reroll & render & collect & choose & worn & wardrobeuc
    web --> curate & reroll & render & collect & choose & worn & wardrobeuc & getimg & views
    scheduler -- "runs the CLI" --> cli

    app --> domain
    app --> ports

    curator -. implements .-> pCurator
    db -. implements .-> pWardrobe & pSuggestion & pJobs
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
| revision | increases on every edit that changes the item, a new photo included; part of the outfit key |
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
| rounds | the sets of outfits offered that day that stand (three, or fewer when the wardrobe makes no more new ones), oldest first; the last is what the user sees |
| withdrawn | the rounds a re-roll offered and an undo took back; they no longer show but stay offered |
| weather, appointments | the context it was curated in; re-rolls reuse it, and it lets taste be learned per context |
| worn | the one fact of what the user wore: set by choosing a suggestion or by recording another outfit |

Its operations:
- **start**: builds the first round from the curator's ranked candidates, keeping the first three that use only active wardrobe items, form valid outfits and are distinct, or as many as there are. Fails only if there is none.
- **reroll**: adds a new round the same way, skipping every outfit already offered that day, so the last one or two outfits a wardrobe makes are offered too. Refused once something is worn; fails if the wardrobe has no new outfit left.
- **choose**: sets worn to one of the current round's outfits. May be changed during the day.

**Supply** (`domain/supply.py`): what the day's available items make, from a curation context: how many outfits (`(tops × bottoms + one-pieces) × shoes × (1 + outerwear)`, accessories left out), how many of them were not offered yet that day, and how many active clothes are in the wash. When they make fewer than three outfits, it names the fewest items of one category that would make three (or a first one when they make none) and every category for which that many is enough. The UI shows it beside a round of one or two outfits, and a re-roll is offered only while an outfit is still new.
- **wear**: sets worn to an outfit that was not suggested. May be changed during the day.
- **undo choice**: clears worn, so the day is unsettled again. Fails when nothing is worn.
- **undo reroll**: moves the current round to withdrawn, so the round before it shows again. Refused once something is worn; fails when there is only one round.
- Derived: the current round, every outfit offered (the rounds and the withdrawn ones), the index of the chosen suggestion (if worn is one of them), and the rejected outfits (everything offered except worn). Rounds are never deleted, only withdrawn, so rejected outfits stay as a taste signal. A withdrawn round stays offered for a second reason: the curator seeds its draw with the number of outfits offered, so a re-roll that forgot the withdrawn round would draw the same outfits again.

**RuleBasedCurator**: builds valid outfits from the available items, keeps those that suit the day, and draws three of them by the user's taste. It leaves accessories out, because they are optional and no rule scores them.

Suitability is a fit score, 0 at best:
- weather fit: minus the distance between the outfit's warmth and a target warmth, and a penalty for no waterproof item when rain is 50 % likely or more. The outfit's warmth is the mean warmth of the base layer plus the outerwear's warmth. The target rises one step per 3.5 °C below 24 °C;
- occasion fit: a penalty for each item that does not suit the strictest dress code of the day (appointments without one are classified by keyword).

The curator keeps the outfits within `fit_tolerance` (1.5) of the best fit, or the three best if fewer are within it, and leaves out the outfits offered earlier that day (`CurationContext.offered`, which `RerollDay` fills).

A wardrobe of 200 items has over a million combinations, so the curator does not build them all. It groups the items that the day's fit cannot tell apart: one category, and the same warmth when there is weather, waterproofing when rain is likely, and suitability for the day's dress code when it has one. The fit is worked out once per combination of groups, and only the combinations that suit the day are built into outfits. A group of more than four items takes part with its three items worn most and one other drawn at random each round, so items worn seldom or never still come up; a smaller group takes part whole, so a small wardrobe is searched in full. Every group takes part, so the best fit is the same as over all combinations. The outfit with the highest score B among all items of the suitable combinations is added when the chosen items miss it (a pair worn together once scores below a pair never worn together, so it can need an item worn little); a branch-and-bound search finds it without building every outfit. When the shortlists hold fewer than three new outfits, every item of every group takes part, so re-rolls offer each outfit a wardrobe makes before they run out.

Taste comes from every worn outfit in the history:
- each item earns a point A per wear;
- each pair of items worn together is counted. The pairs are ranked by their count (equal counts share a rank), and the rank sets a factor that falls linearly from `most_chosen_factor` (×1.3) for the most chosen to `least_chosen_factor` (×0.1) for the least chosen. A pair never worn together has no factor, which counts as ×1;
- an outfit's score adds up each item's points times the factors of its pairs with the other items: B = A1 × C12 × C13 + A2 × C12 × C23 + A3 × C13 × C23. With outerwear, each of the four items is scaled by its three pairs.

Three outfits are drawn from the suitable ones, ranked by B:
- the first two at random, each as likely as its share of the total score (evenly when no outfit has a score yet);
- the third by the halves of the ranking, split at the median (the median is in the upper half). If both first outfits are in the upper half, the third is drawn evenly from the lower half, so that outfits with no score yet still come up. If both are in the lower half, the third is drawn by score from the upper half. If one is in each, the third is drawn by score from all the rest. If the half the rule names is empty, the third is drawn by score from all the rest.

The draw is seeded with the day and the number of outfits already offered, so the same context always gives the same outfits and each re-roll draws anew. After the three, the curator yields the remaining suitable outfits best score first.

Every threshold, weight and keyword above is a field of `CurationSettings`, injected into `RuleBasedCurator`. The defaults are the values above. `config.py` reads and writes the settings from a JSON file, which the composition root loads at startup.

## 5. Application (`outfit_planner.application`)

Ports are `typing.Protocol`s in `application/ports.py`:

| Port | Responsibility |
| --- | --- |
| WardrobeRepository | list active items, list retired items, load items by id (retired included), save an item |
| SuggestionRepository | load a day, load every day before a date, save a day (one record per day) |
| WeatherProvider | the forecast for a day; fails with "source unavailable" |
| PlaceFinder | the places called a name, best match first, each with its region, country, coordinates and time zone; fails with "source unavailable" |
| AppointmentSource | the appointments on a day; fails with "source unavailable" |
| OutfitCurator | given a curation context, yield candidate outfits best first |
| OutfitImageGenerator | `start`: given the outfit's items with their photos, the day's occasion (a dress code, or none) and the user's photo (or none), start rendering an image of the user, or of a model, wearing the outfit in a scene for the occasion, and return at once a `Submission`: the `RenderJob` token and the credits the generator bills for it (none when it does not say); `check`: ask once about a job, returning the image when it is ready, nothing while it renders, and failing when it ended without one (`ImageModerated` when it was refused as unsafe). Neither waits. Prompt building and what the token means stay in the adapter |
| Renders | by outfit key, the render under way (its job and start time) or how the last one failed (a typed reason: photo unavailable, not started, no image, timed out, moderated, over budget; the details; when), each with how many times the outfit was tried: put, remove and list |
| CostLedger | every render the generator accepted, with the user's date, the moment, the outfit key and its cost in credits: add, and list a day's charges |
| ImageStore | get or put a generated image by outfit key |
| UserPhotoStore | the one photo of the user, with the hash of its bytes; setting a new one replaces it |
| ItemPhotoStore | put a photo (returns its hash as the reference) and get it back by reference |
| Clock | today's date in the user's time zone, and the current moment |

Images and photos travel as bytes plus a media type. The user's location and time zone are configuration given to the weather adapter and the clock at the composition root; the domain never sees them.

Use cases, one class each, with their dependencies passed in at construction:

| Use case | Input → output | Behaviour |
| --- | --- | --- |
| CurateDay | date → the day | Idempotent. Returns the saved day if there is one. A day before today that has none stays without: it fails rather than curating the past. Otherwise builds the curation context (weather or appointments left empty when their source is unavailable), asks the curator, starts the day, saves. |
| RerollDay | date → the day | Refused for a day before today. Builds the context from the day's saved weather and appointments (no new fetch, so all rounds share one context) plus the current wardrobe and history, asks the curator, re-rolls, saves. |
| PlanDayRenders | date → the occasion, the user's photo and each outfit of the current round with its items and image key, and whether that round is the one the day was curated with | If the scene from appointments is opted in, derives the day's occasion from its saved appointments (the strictest dress code, as the curator infers it); otherwise there is none. Loads the user's photo, if any. Shared by the two use cases below and by views that show which images exist. |
| RenderDayImages | date → how many renders started, and why others did not | Idempotent and quick. For each planned outfit with neither an image nor a render under way, loads the items' photos, starts the render, records the job with its start time and adds its cost to the ledger. The first tries of a round start together, so the user can swipe through all three pictures: those of the day's first round always, those of a re-rolled round only while today's charges are below the daily budget (`daily_budget_credits`, 100 credits by default). A failed outfit is started again while the budget is not spent, up to three tries until its failure is forgotten, but never after moderation, since the same request is refused again. An outfit the budget keeps back is recorded as over budget, which is no try, and starts when the budget allows. An outfit whose item photo is gone, or that the generator refuses, is recorded as failed with its reason, and the other outfits still start. |
| CollectImages | nothing → how many images were stored, failed or still render | Checks each render under way once. A finished image is stored and its job removed; one that ended without an image (moderated, expired, refused), or is still not done after the render timeout (`render_timeout_min`, 30 minutes by default), is recorded as failed, so the next `RenderDayImages` may start it again. A failure is forgotten after a day, so the file stays small; a moderated one is kept, so it is never started again. Asks nothing when no render is under way. |
| ChooseOutfit | date, index → the day | Loads, chooses, saves. |
| UndoChoice / UndoReroll | date → the day | Loads, undoes the choice or the last re-roll, saves. |
| RecordWornOutfit | date, item ids → the day | Loads the items, builds the outfit (retired items allowed: it records the past), wears it, saves. No image is rendered for it. |
| AddItem / ReviseItem / RetireItem / UnretireItem | item fields (and photo) → item | Adding needs a photo; revising may replace it. The photo is stored first, then the item with its reference, so a failure leaves at most an unused photo. A revision that changes nothing keeps the item as it is, so its images are not drawn again. Unretiring brings a retired item back. |
| SetUserPhoto | photo → its hash | Sets the photo of the user that outfit images show wearing each outfit. |
| WashItem | item id, date → item | Washes the item by hand on that day. It is in the wash from that day for its cycle's days. An item without a wash cycle cannot be washed. |
| GetOutfitImage | outfit key → image or nothing | For the UI to show an image or a placeholder. |
| GetDayView | date → the day's view | Read-only, for the UI, so routes do no joining. Each outfit of the current round with its items, image key, image state (ready, rendering, failed, or waiting for a render) and whether it is worn; an outfit worn that was not one of them; the weather, the appointments, the earlier rounds (each outfit with its image key in the day's scene and its image state, so a picture drawn while its round was current still shows), the day's `Supply` and whether a re-roll is allowed (nothing worn and an outfit still new). Fails if the day was not curated. |
| GetDaySupply | date → the day's `Supply` | Read-only. Counts the outfits the day's available items make, and those offered that day if it was curated. The CLI and the empty Today page use it to say what to add. |
| GetHistory | date → the saved days before it | Read-only, for the History page. The latest day first, each with the items worn on it (retired ones included), or none. |
| GetWardrobeView | date → the active items with their wash state | Read-only. The active items in category order, each with the last day it is in the wash. That day comes from asking `CurationContext.available` day by day, so the wash rules stay in the domain. |

## 6. Adapters and composition root

```
src/outfit_planner/
  domain/            wardrobe.py outfit.py context.py suggestion.py supply.py curation.py errors.py
  application/       ports.py curate_day.py reroll_day.py render_day_images.py wear.py wardrobe.py day_view.py
                     history.py
  adapters/
    inbound/
      cli/           the `outfit-planner` command: today, reroll, choose, wore, undo (choice or reroll), weather, items (`--retired` for the retired ones), add, edit, retire, unretire, wash, me, render, collect, images, schedule (schedule.py prints the OS scheduler entries)
      web/           the Flask app (app.py; `outfit-planner serve`): the day page, Today at `/` and any other day at `/day/<date>` (wear, re-roll, earlier rounds, record another outfit; the notice after a choice, a re-roll or a retire has an Undo button; a past day offers no re-roll and starts no pictures, but its choice can be changed; Today links to tomorrow), History (the past days with what was worn, and a date field that opens any day), Wardrobe (filter, add with a photo upload, edit with an optional new photo, wash, retire, and a Retired filter to restore retired items), Settings (the settings file and the secrets; `settings_form.py` maps the form to the raw settings object that `parse_settings` validates, secrets are write-only; a city search fills the location), Setup (the day page sends a data folder without `settings.json` or without an active item there: its city, an optional BFL key, its first clothes), images and photos by key, and the image states for the page's polling; Jinja templates, static CSS and JS, the self-hosted Archivo font
    outbound/
      persistence/   WardrobeRepository, SuggestionRepository, Renders, CostLedger as JSON files (wardrobe.json, days/YYYY-MM-DD.json, renders.json, costs.json)
      weather/       Open-Meteo WeatherProvider and PlaceFinder (its geocoding API, English names); NoWeather when no location is set
      calendar/      IcsCalendar, the ICS-feed AppointmentSource (ics_feed.py); NoCalendar without a feed URL
      imaging/       the BFL OutfitImageGenerator for FLUX.2 and FLUX virtual try-on, and its BflSettings (prompts, scenes, API client; bfl_flux.py); shrink.py scales photos down, collage.py merges the item photos into the one garment image of a try-on; NoImageGenerator without an API key
      storage/       ItemPhotoStore, UserPhotoStore and ImageStore as files (photos/, user/: <sha256>.<ext>; images/<outfit key>.<ext>)
      curation/      later: an LLM-backed OutfitCurator
      clock.py       SystemClock: today in the configured time zone, and the current moment
      http_fetch.py  fetch: a GET with a hard time limit and a size cap, used by the weather, city search and calendar adapters
  config.py          the JSON settings file: parse into Settings (CurationSettings, Location, BflSettings), write back; like the composition root, it may import adapter settings
  bootstrap.py       composition root: reads settings.json in the data folder, builds adapters, wires use cases
tests/
  fakes.py           in-memory implementation of every port
  conftest.py        clears OUTFIT_PLANNER_CALENDAR_URL, so no test reads a real calendar
  domain/ application/ adapters/
  ui/                browser tests: `outfit-planner serve` on a temporary data folder, driven by Playwright's Chromium
```

Flows:
- **Daily job** (the OS scheduler, shortly before the user's morning): `outfit-planner render` runs `CurateDay`, then `RenderDayImages`, and exits as soon as the renders have started.
- **Collector** (the OS scheduler, every minute or few): `outfit-planner collect` runs `CollectImages` and exits. With no render under way it reads one small file and stops.
- **User opens today**: the route calls `CurateDay`, which is a fast read on a normal day and curates if the job did not run. It returns the day immediately and calls `RenderDayImages`, which only starts renders that are missing. Images are fetched by `OutfitKey`; the UI shows a placeholder until the collector has stored one. While a picture is being drawn, the page asks `/day/<date>/images/status` every ten seconds, at most 90 times; that route runs `CollectImages` once and answers each outfit's image state, so the open page shows pictures as they arrive.
- **User wants new outfits**: `RerollDay`, then `RenderDayImages`; the collector stores the images. Up to three; refused once something is worn, when the wardrobe makes no new outfit, or for a day that is over.
- **User picks an outfit**: `ChooseOutfit`. **User wore something else**: `RecordWornOutfit`. Either way, tomorrow's `CurateDay` sees `worn` through the suggestion repository. **User undoes**: `UndoChoice` or `UndoReroll`; undoing a retire is `UnretireItem`.

## 7. Invariants and where they are enforced

| Invariant | Enforced by |
| --- | --- |
| Each round has one to three distinct, valid outfits, fewer than three only when the wardrobe makes no more new ones | `DailySuggestion` / `start` / `reroll` |
| A re-roll offers no outfit already offered that day, withdrawn rounds included | `DailySuggestion.reroll` |
| No re-roll, and no undo of one, after something is worn | `DailySuggestion.reroll` / `undo_reroll` |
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

- **FLUX 3.1 image requests** (decided 2026-12-21). The Settings page can switch between `flux-2-pro` and `flux-3.1-image`. For `flux-3.1-image`, the adapter sends reference photos in the endpoint's `images` array and omits FLUX.2-only fields (`disable_pup` and `seed`); it takes a `safety_tolerance` of at most 4, so 5 is sent as 4, and a size under 250,000 pixels, under 177 on a side or beyond 8:1 is refused in the settings; other configured models keep the FLUX.2 request shape. The configured model does not draw try-ons: with a photo of the user and `try_on` on, the image comes from `vto-v2` whichever model is set.
- **Single user** (decided 2026-12-17). There is no `UserId` in the domain, the ports or the stored data. The user's location and time zone are app configuration. Supporting several users later would mean adding a `UserId` to every port and to `DailySuggestion`, plus a data migration.
- **Rule-based curation first** (decided 2026-12-17). `RuleBasedCurator` in the domain is the only curator for now. An LLM curator may come later as an adapter in `adapters/outbound/curation/`, implementing the same `OutfitCurator` port, with no change to the use cases.
- **Re-roll, keeping rejected outfits** (decided 2026-12-17). The user can ask for three new outfits until something is worn that day. Each re-roll adds a round; earlier rounds are kept in the history.
- **Small wardrobes get what they make** (decided 2026-12-20). A wardrobe that makes fewer than three new outfits offers the one or two it has instead of failing, and the app says how many items of which category to add for three. A round is short only when nothing else is new, so no combination is left out.
- **Record outfits worn outside the suggestions** (decided 2026-12-17). The user can record any valid outfit from the wardrobe as what they wore. It replaces the chosen suggestion as the day's taste and variety signal.
- **Outfit images show, if set, the user and, opted in, the day's occasion** (decided 2026-12-18). By default every outfit image is set in a neutral studio. With `scene_from_appointments` on (in the `imaging` section of `settings.json`), the scene follows the day's appointments, but only through the dress code the domain infers from them (no appointments: still the studio). Appointment titles and places never leave the app, so nothing private from the calendar goes to the image provider, and an outfit's image is reused across days with the same occasion. The user may set one photo of themselves; the outfit is then shown on them (how, since 2026-12-23: the next entry). Both are part of the image key.
- **Virtual try-on on the user's own photo** (decided 2026-12-23). Once the user has set a photo of themselves, outfit images come from BFL's FLUX virtual try-on instead of FLUX.2, following BFL's guide (https://docs.bfl.ai/flux_tools/flux_vto): the person stays as in the photo, with their face, pose and background, and only the clothes change. The guide asks for one garment image, so the item photos are merged on a white canvas. A try-on cannot place the user in a scene, so with `scene_from_appointments` on, or with `try_on` off, the user's photo stays the first reference image of a FLUX.2 render, as before. Without a photo of the user nothing changes. The best photo is full-body, in plain, close-fitting clothes, because traces of the clothes in the photo may stay in the image. The image key does not include the model, so images already stored are reused: only outfits without one are drawn as a try-on, and setting a new photo of the user has every outfit drawn anew.
- **Image renders never block; the OS scheduler drives them** (decided 2026-12-18). The app will most likely run on low-end hardware (a small home server or single-board computer), so no process of ours stays in memory waiting for images, and nothing waits on a render. A FLUX render takes from seconds to minutes, so the image generator port is split in two: `start` submits and returns a job token at once, `check` asks once and returns the image or nothing yet. The renders under way, with their start times, and the last failure of each are a file (`renders.json`), so they survive between processes. A render still not done after `render_timeout_min` counts as failed, so a job that never finishes cannot hold its outfit forever. The operating system's scheduler runs two short commands: `render` once a day (curate the day and start its renders) and `collect` every few minutes (store what is ready). Both exit as soon as their work is done, so between runs the app uses no memory or CPU, and a reboot or a crash loses nothing. `collect` with no render under way reads one file and exits, so running it every minute costs next to nothing. Cron on Linux and macOS, Task Scheduler on Windows; `outfit-planner schedule` prints the entries, and the user installs them, so the app never changes their system behind their back. Rejected: a background thread or worker process that polls (it keeps a Python process resident and dies with it, losing its renders), and BFL's webhooks (they need a public HTTPS endpoint on the user's machine). Until an image is stored, a UI shows a placeholder.
- **Web UI: Flask and Jinja, started on demand** (decided 2026-12-18). Pages are rendered on the server; forms post and redirect, so the UI works without JavaScript. The only script asks for the image states while a picture is being drawn and confirms retiring an item. There is no build step, no single-page app and nothing from a CDN; the Archivo font is self-hosted with its OFL licence. `outfit-planner serve [--host 127.0.0.1] [--port 8000]` runs Werkzeug's server in the foreground until it is stopped, so there is still no daemon, and the OS scheduler still runs `render` and `collect`. The server is Werkzeug's development server, which warns at start; for one user on a home machine it is enough. It binds to 127.0.0.1 by default and has no login there, because the app is single-user. Any address that is not loopback needs a password (`OUTFIT_PLANNER_PASSWORD` or the file `password` in the data folder, read like the other secrets), or `serve` refuses to start; with a password the app asks for it on a sign-in page and keeps the browser signed in with a signed session cookie (`SameSite=Lax`, `HttpOnly`) whose key is drawn at start, so a restart signs everyone out. Requests must name this machine in their Host header: an IP address, `localhost`, the bound host or a name given with `--allow-host`. That stops a web page from reaching the app through a domain that points at it (DNS rebinding); an IP address cannot be such a domain, so any is accepted. Every response carries a Content-Security-Policy that lets pages load only the app's own files (`default-src 'self'`, `form-action 'self'`, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, `Referrer-Policy: same-origin` (forms keep their Origin, other sites learn nothing) and `X-Content-Type-Options: nosniff`. A form is accepted only when its Origin or Referer is the app itself, so another site cannot post one. Opening Today curates the day and starts paid renders, so a request that another site starts in the background (a picture, a script, a fetch, a frame or a form, as the browser's `Sec-Fetch-Site`, `Sec-Fetch-Mode` and `Sec-Fetch-Dest` headers tell) is refused; only a link the user follows to the app is answered. A browser that sends no such headers is answered as before. Every request that calls use cases holds the data folder's lock, the same `flock` the CLI takes, so the server and scheduled runs never interleave. Neither waits for it longer than 15 s: then a command fails saying the folder is busy, and a request gets a 503 page that says to try again in a moment. An error no view expected answers 500 with a plain page; the traceback goes to the terminal, and a stored file that cannot be read is named on the page. The lock opens its file anew for each request, so threads of the server exclude each other too, and the server runs threaded. Images and photos are served without the lock, because their files are written whole and named by content, with a cache header that never expires. The web adapter calls the same `App` from `bootstrap.py` as the CLI. Rejected: a single-page app or HTMX (a build step or more moving parts for a few forms), and a resident worker that waits on renders.
- **Item photos are required** (decided 2026-12-17). Every item has a photo, and the image adapter passes the photos to the model as reference images, so the generated outfit looks like the user's own clothes. This rules out text-only image models for the generator adapter. The inbound adapters decode each photo on intake (`add`, `me`, the web form) with the imaging adapter's `shrink`: bytes that are no image, or an image of more than 64 megapixels, are refused (OpenCV checks the size in the header before it decodes, so a small file that unpacks into a huge image never fills the memory), and the photo is stored with at most 4 MP, the most a render may send; a JPEG or PNG within that is stored as it is.
- **The curator suggests no accessories** (decided 2026-12-17). `RuleBasedCurator` builds its combinations without accessories, because no rule scores them and each accessory would multiply the number of combinations. The user can still record an outfit with accessories as what they wore.
- **Curator settings in a file** (decided 2026-12-17). The curator's thresholds, weights and dress-code keywords are `CurationSettings`, injected at the composition root and read from a JSON settings file. JSON, because the standard library can both read and write it. Keyword lists in the file replace the default table whole, so a saved file loads back unchanged.
- **Taste by item points and pair factors, drawn at random** (decided 2026-12-19). The user's own design: items earn points per wear, pairs worn together scale the outfit score by their rank, and the round is drawn at random weighted by score, with the third outfit taken from the other half of the ranking when the first two share one. The draw replaces the deterministic ranking, so a favourite comes up often but not every day, and the lower-half pick keeps new outfits in the offer. Weather and dress code filter before taste rather than adding to the score, so taste never offers an outfit for the wrong weather. Rejected rounds and recently worn items no longer change the score; the history still keeps the rejected rounds. Rejected: a guarantee of one never-worn outfit per round, which the median rule replaces. Removed settings: `taste_weight`, `rejected_outfit_penalty`, `recently_worn_item_penalty`, `variety_days`, `taste_days`; a settings file that still names one is refused at startup with the name.
- **Outfits may be worn on several days** (decided 2026-12-17). The curator no longer drops yesterday's outfit.
- **Wash cycles per item** (decided 2026-12-17). Each item can set how many wears it takes before washing and how many days the wash takes. Every n-th wear sends the item to the wash for the days after that wear, and the curator does not suggest it until it is back. The state is derived from the worn history, not stored, so changing the day's choice never leaves a wrong counter. Recording an outfit that was worn still accepts items in the wash. The user can also wash an item by hand. That is the one wash fact the history cannot hold, so the item stores the day of its last hand wash.

### Stack (decided 2026-12-17)

- **Tooling:** uv, pytest, ruff, pyright. Commands are in `AGENTS.md`.
- **Weather: Open-Meteo.** No key. The adapter is configured with the user's coordinates and time zone and maps the daily forecast (min/max temperature, precipitation probability, wind, weather code) to `DailyWeather`. The city search of the web UI uses Open-Meteo's geocoding API (`geocoding-api.open-meteo.com/v1/search`, also without a key, asked for English names), which gives each place its coordinates and IANA time zone, the three fields of the `location` section.
- **Appointments: ICS feed URL.** The adapter fetches the private iCal link, expands recurring events, and returns the day's events in the user's time zone. `dress_code` is `None` unless the event text marks it; the curator infers it otherwise. It parses the feed with `icalendar` and expands it with `recurring-ical-events`, which honours `EXDATE` and overridden occurrences. An event is on the day when it overlaps the day from midnight to the next midnight in the time zone of `location`, or in the machine's local time without a location; an event that ends at midnight is not on the next day. Multi-day events are on each of their days. An all-day event runs from midnight to midnight, a time without a zone counts as a time in the user's zone, and an event without an end takes no time (an all-day one lasts a day), as RFC 5545 says. Cancelled events (`STATUS:CANCELLED`) are left out. The event text marks the dress code with a line `Dress code: <name>` in its description, such as `Dress code: smart casual`; an unknown name leaves it `None`. A `webcal://` link is fetched over HTTPS, and any scheme but `http`, `https` and `webcal` stops the app at startup. The feed is fetched within 20 s and at most 20 MB. A feed that cannot be fetched or parsed makes the source unavailable, so the day is curated without appointments. The URL is a secret, because anyone who has it can read the calendar. It is never stored in `settings.json` and no message names it: the composition root reads it from the `OUTFIT_PLANNER_CALENDAR_URL` environment variable or, for scheduled runs, from the file `calendar_url` in the data folder (to be kept readable by the user only), as it reads the BFL key. Without a URL the app keeps `NoCalendar`.
- **Outfit images: Black Forest Labs API, FLUX.2 [pro] and FLUX virtual try-on.** Without a photo of the user, with `try_on` off or with `scene_from_appointments` on, an image is a FLUX.2 render: `POST /v1/flux-2-pro` on `https://api.bfl.ai` (or a regional endpoint) with the key in the `x-key` header. FLUX.2 [pro] accepts up to 8 reference images through the API (`input_image`, `input_image_2` … `input_image_8`; the playground allows more for [max]). The adapter sends the user's photo, when there is one, as image 1 and the item photos after it, base64-encoded, base layer first and accessories last. BFL bills input megapixels, so each photo is first shrunk with OpenCV to `reference_max_pixels` (1 MP by default; a photo within it that is already a JPEG or PNG goes unchanged, anything else is re-encoded as JPEG, turned upright by its EXIF orientation, with transparency laid on white). The request also carries `safety_tolerance` (2 by default, at most 5) and a `seed` derived from the rest of the request, so a retry of the same outfit renders the same way. The cost, input and output megapixels the submission reports are logged, and `start` returns the cost, which goes into `costs.json`. The prompt names the person from image 1 (or one adult), the scene for the day's occasion, and each item by its category and name with the number of its reference image; colours and descriptions are left out, because the photos show them. The prompt is a template, `prompt_template` in the settings (one text or a list of lines), with the placeholders `{wearer}`, `{scene}`, `{items}` and `{keep_person}`; `{items}` is required because it ties each item to its reference image, and a template with an unknown placeholder or unbalanced braces is refused when the settings load. Like a changed scene, a changed template applies to new renders only: images already stored are keyed by outfit and occasion, not by prompt, so they are reused. If an outfit has more items than reference slots, the accessories past the limit are named in text only. With a photo of the user, an image is otherwise a try-on: `POST /v1/flux-tools/vto-v2` with `prompt`, `person`, `garment`, `output_format`, `safety_tolerance` and `seed`. `person` is the user's photo and `garment` is one image, each within `reference_max_pixels` (1 MP by default, the size the guide recommends). The garment image is a single item's own photo, or all the item photos merged by `collage.py` as a JPEG: a white grid of square cells, in the order the prompt names the items, each photo scaled down to its cell (never up) with its shape kept and a white margin around it. The number of reference images does not limit it, so every item is on the canvas. The photos are decoded one at a time, so only one is in memory at full size. The prompt is the guide's formula, `The person of image 1, maintaining exactly their face and pose, wearing the … of image 2.`, with each item's name and, unlike for FLUX.2, its description in parentheses, because the guide says that a concise description, of the fit for instance, improves the result. The API reference says that BFL generates its own edit instruction from the two images and uses the prompt we send as a fallback. The endpoint takes no size, so the image has the size of the person image; the model, number of reference images, width and height, prompt upsampling, scenes and prompt template do not apply to a try-on. The rest is the same for both. The API runs asynchronously: the submission answers a `polling_url` (the docs require polling that URL, not a fixed one), which answers `Pending`, `Reasoning` or `Generating` until `Ready` with a `result.sample` URL on a `delivery.*.bfl.ai` host that expires after ten minutes; `Error`, `Request Moderated`, `Content Moderated`, `Task not found` and `No Card Generated` end the task without an image. FLUX.2 [pro] rewrites (upsamples) the prompt by default; the adapter turns that off (`disable_pup`), since the task is plain, unless `prompt_upsampling` is set. The adapter never waits: `start` submits and returns the polling URL as the job token, and `check` asks it once; `Ready` downloads the image at once, a rate limit, a server error or a lost answer while checking means "check again later", and any other status means it is still rendering. Rate limits and server errors at submission fail the start, which the next `render` retries. The key is checked against the job's URL too, so a stored job cannot send it elsewhere: The key is sent only to BFL hosts over HTTPS (plain HTTP only to this machine, for a local stand-in), never to the sample URL, and a redirect to any other host loses it. Any failure is `ImageGenerationFailed`: at start, `RenderDayImages` records the outfit as not started; at check, `CollectImages` records it as ended without an image, or as moderated for `Request Moderated` and `Content Moderated` (`ImageModerated`); the next `render` starts it again within the retry policy, a moderated one never (a sample expires after ten minutes, so an image not collected in time is rendered anew). FLUX.2 output is 768×1024 JPEG by default (width and height multiples of 16, at most 4 MP). The endpoint, whether to try outfits on the user's photo (`try_on`, on by default), the model, number of reference images, size, format, prompt upsampling, request timeout, render timeout, daily budget, whether the scene follows the appointments (off by default), the scene for each dress code and the prompt template are `BflSettings`, read from the `imaging` section of `settings.json`; what the API fixes (its statuses, the 8-image and 4 MP limits) stays in code. Nothing outside the adapter sees BFL URLs. The API key is a secret, never stored in the repository or in `settings.json`: the composition root reads it from the `BFL_API_KEY` environment variable or, because scheduled runs do not see the user's shell, from the file `bfl_api_key` in the data folder (to be kept readable by the user only). Without a key, `render` fails with a message saying so. Sources: the API's OpenAPI schema (`https://api.bfl.ai/openapi.json`, `Flux2Inputs` and `StatusResponse`) and docs.bfl.ai (integration guide, errors, FLUX.2 image editing), checked 2026-12-17; for the try-on, the schema's `/v1/flux-tools/vto-v2` and the guide above, checked 2026-12-23.
- **JSON files and a command line first** (decided 2026-12-17). The user drives the app from a terminal with `outfit-planner`, an argparse CLI. The data lives in one folder, `$OUTFIT_PLANNER_HOME` or `~/.outfit-planner`: `settings.json`, `wardrobe.json` (one object keyed by item id), `days/YYYY-MM-DD.json` (one file per day), `photos/<sha256>.<ext>`, `user/<sha256>.<ext>` (the user's own photo, set with `outfit-planner me`), `images/<outfit key>.<ext>` (the generated images), `renders.json` (the renders under way and the ones that failed), `costs.json` (what each started render cost) and, optionally, the secrets `bfl_api_key` and `calendar_url`. JSON, because the standard library reads and writes it and a single user needs no database server. Each write replaces a whole file at once: a temporary file of its own is flushed to the disk, moved into place and the folder flushed too, so neither a crash nor a power cut leaves half a file. Every file is readable by the user only, `settings.json` included, since its `location` places their home. A day file that does not decode (empty, cut short or edited by hand) is moved aside as `days/<date>.json.<random>.damaged` with a warning, so that day reads as never curated and the other days stay history; a file that cannot be read at all, and a damaged wardrobe or `renders.json`, still stop the command with an error. A `location` section in `settings.json` turns on the Open-Meteo forecast and sets the time zone of today. Appointments come from the ICS feed once its URL is set; without it the CLI curates without them. `outfit-planner render` starts the day's images, `collect` stores the finished ones, `images` shows each outfit's image file or that it is pending, or why it failed, and `schedule` prints the scheduler entries that run `render` daily and `collect` every few minutes.
- **Web UI: Flask with Jinja templates** (decided 2026-12-18). See the decision above. The alternatives weighed, with what each does well and why it lost:
  - **FastAPI or Starlette.** Good at typed request validation (Pydantic) with generated API docs, and async handles many slow requests at once. Rejected: the use cases are plain synchronous calls for one user, so async buys nothing; they need an ASGI server such as Uvicorn as another dependency; and they are built for JSON APIs, with forms and templates as add-ons.
  - **The standard library's `http.server`.** No dependency at all and the smallest footprint, so nothing to update. Rejected: routing, multipart uploads (the `cgi` module is gone since Python 3.13), cookies, templates and escaping would all be written by hand, which is more code to get right, much of it security-relevant.
  - **A single-page app.** Rich interaction in the browser without a reload per click. Rejected: it needs a build step, a JSON API and a JavaScript toolchain for a handful of forms.
  - **HTMX on top of server-rendered pages.** Swaps parts of a page without a build step, from one small script. Rejected: full-page forms that post and redirect already cover every action, so it would be one more moving part for little gain; it can still be added later without changing the stack.
  - Jinja was not chosen separately: it is Flask's own template engine, escapes by default, and fits pages rendered on the server.
