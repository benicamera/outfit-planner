# Architecture

Status: design agreed, before any code. Product and stack decisions are in section 7. The web framework and the database are deliberately not decided yet; nothing in the domain or application layer depends on them.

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

`GetTodaysOutfits` loads wardrobe, history, weather and appointments, calls a domain `curate()` function, calls the image generator for each outfit, saves the outfits, and returns them. A separate `OutfitHistoryRepository` records the outfit the user chooses.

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

## 3. Domain (`outfit_planner.domain`, standard library only)

```python
# wardrobe.py
ItemId = NewType("ItemId", str)
PhotoRef = NewType("PhotoRef", str)   # sha256 of the photo bytes; the photo store owns the bytes

class Category(StrEnum):
    TOP = "top"; BOTTOM = "bottom"; ONE_PIECE = "one_piece"
    OUTERWEAR = "outerwear"; SHOES = "shoes"; ACCESSORY = "accessory"

class DressCode(StrEnum):
    SPORT = "sport"; CASUAL = "casual"; SMART_CASUAL = "smart_casual"
    BUSINESS = "business"; FORMAL = "formal"

@dataclass(frozen=True)
class ClothingItem:
    id: ItemId
    revision: int                 # bumped on every edit; part of OutfitKey
    name: str
    category: Category
    colors: tuple[str, ...]
    warmth: int                   # 1 (very light) .. 5 (very warm)
    waterproof: bool
    dress_codes: frozenset[DressCode]
    description: str              # free text, used by curators and image prompts
    photo: PhotoRef               # required; the image model's reference for this item
    retired: bool = False         # retire, never delete: history refers to items

    def revise(self, **changes) -> "ClothingItem": ...  # returns revision + 1, also for a new photo
```

```python
# outfit.py
@dataclass(frozen=True)
class Outfit:
    item_ids: tuple[ItemId, ...]  # sorted; a value object, equal by content

    @staticmethod
    def compose(items: Sequence[ClothingItem]) -> "Outfit":
        """Raises InvalidOutfit unless: (exactly one top and one bottom) or
        exactly one one-piece; exactly one pair of shoes; at most one outerwear;
        any number of accessories; no retired items."""

@dataclass(frozen=True)
class OutfitKey:                  # content address for the outfit's image
    value: str                    # sha256 over sorted (item_id, revision); a new photo bumps the revision

    @staticmethod
    def of(items: Sequence[ClothingItem]) -> "OutfitKey": ...
```

```python
# context.py
@dataclass(frozen=True)
class DailyWeather:
    min_temp_c: float
    max_temp_c: float
    precipitation_probability: float  # 0..1
    wind_kmh: float
    summary: str

@dataclass(frozen=True)
class Appointment:
    title: str
    start: datetime
    end: datetime
    location: str | None
    dress_code: DressCode | None      # explicit if the source knows it, else inferred by the curator

@dataclass(frozen=True)
class CurationContext:
    day: date
    wardrobe: tuple[ClothingItem, ...]          # active items only
    weather: DailyWeather | None                # None = provider unavailable
    appointments: tuple[Appointment, ...] | None  # None = source unavailable
    history: tuple["DailySuggestion", ...]      # recent days, newest first
```

```python
# suggestion.py
Round = tuple[Outfit, Outfit, Outfit]

@dataclass(frozen=True)
class DailySuggestion:
    day: date
    rounds: tuple[Round, ...]                   # oldest first; the last is what the user sees
    weather: DailyWeather | None                # the context it was curated in, reused by re-rolls
    appointments: tuple[Appointment, ...] | None  # and kept so taste can be learned per context
    worn: Outfit | None = None                  # the one fact of what the user wore that day

    @staticmethod
    def start(ctx: CurationContext, candidates: Iterable[Sequence[ItemId]]) -> "DailySuggestion":
        """First round: the first three candidates that resolve to items in
        ctx.wardrobe, compose into a valid Outfit and are distinct.
        Raises NotEnoughOutfits otherwise."""

    def reroll(self, ctx: CurationContext, candidates: Iterable[Sequence[ItemId]]) -> "DailySuggestion":
        """Appends a new round picked the same way, skipping every outfit already
        offered today. Raises AlreadyWorn if worn is set, NotEnoughOutfits if the
        wardrobe has no three new outfits left."""

    def choose(self, index: int) -> "DailySuggestion":
        """worn = current[index]. May be changed during the day."""

    def wear(self, outfit: Outfit) -> "DailySuggestion":
        """worn = outfit, for an outfit that was not suggested. Validity is checked
        by Outfit.compose before this is called. May be changed during the day."""

    @property
    def current(self) -> Round: ...             # rounds[-1]
    @property
    def chosen_index(self) -> int | None: ...   # index of worn in current, if it is there
    @property
    def rejected(self) -> frozenset[Outfit]: ...  # every offered outfit except worn
```

`worn` is the only state for "what the user wore": choosing a suggestion and recording another outfit both set it, and `chosen_index` is derived. Re-rolls never delete a round, so rejected outfits stay in the record as a taste signal.

```python
# curation.py: default curator; satisfies the OutfitCurator port structurally
class RuleBasedCurator:
    def propose(self, ctx: CurationContext) -> Iterable[Sequence[ItemId]]:
        """Enumerates valid combinations and ranks them by a score:
        - weather fit: warmth vs. temperature, waterproof/outerwear vs. rain;
        - occasion fit: every item covers the strictest dress code of the day
          (appointments without one are classified by keyword);
        - taste: similarity to recently worn outfits, penalty for outfits in `rejected`;
        - variety: penalty for items worn in the last few days, none for an outfit worn yesterday.
        Yields candidates best first; DailySuggestion picks the three it keeps
        (and, on a re-roll, skips outfits already offered today)."""
```

## 4. Application (`outfit_planner.application`)

Ports, as `typing.Protocol`, in `application/ports.py`:

```python
class WardrobeRepository(Protocol):
    def active_items(self) -> Sequence[ClothingItem]: ...
    def get_many(self, ids: Iterable[ItemId]) -> Sequence[ClothingItem]: ...  # includes retired
    def save(self, item: ClothingItem) -> None: ...

class SuggestionRepository(Protocol):
    def get(self, day: date) -> DailySuggestion | None: ...
    def recent(self, before: date, limit: int) -> Sequence[DailySuggestion]: ...
    def save(self, suggestion: DailySuggestion) -> None: ...   # upsert by day

class WeatherProvider(Protocol):
    def forecast(self, day: date) -> DailyWeather: ...         # raises SourceUnavailable

class AppointmentSource(Protocol):
    def appointments_on(self, day: date) -> Sequence[Appointment]: ...  # raises SourceUnavailable

class OutfitCurator(Protocol):
    def propose(self, ctx: CurationContext) -> Iterable[Sequence[ItemId]]: ...

@dataclass(frozen=True)
class ImageData:                                # used for item photos and generated images
    data: bytes
    media_type: str

@dataclass(frozen=True)
class ItemReference:
    item: ClothingItem
    photo: ImageData

class OutfitImageGenerator(Protocol):
    def render(self, references: Sequence[ItemReference]) -> ImageData: ...
    # The adapter builds the prompt from the items' descriptions and passes their
    # photos to the model as reference images, so it needs a model that accepts
    # several reference images.

class ImageStore(Protocol):                     # generated outfit images
    def get(self, key: OutfitKey) -> ImageData | None: ...
    def put(self, key: OutfitKey, image: ImageData) -> None: ...

class ItemPhotoStore(Protocol):                 # content-addressed: the ref is the sha256 of the bytes
    def get(self, ref: PhotoRef) -> ImageData: ...
    def put(self, photo: ImageData) -> PhotoRef: ...

class Clock(Protocol):
    def today(self) -> date: ...                               # in the user's time zone
```

The user's location and time zone are configuration given to the weather adapter and the clock at the composition root; the domain never sees them.

Use cases (one class each, dependencies passed to `__init__`):

| Use case | Signature | Behaviour |
| --- | --- | --- |
| `CurateDay` | `(day: date) -> DailySuggestion` | Idempotent. Returns the saved day if there is one. Otherwise builds the `CurationContext` (weather or appointments become `None` when their source is unavailable), calls the curator, `DailySuggestion.start`, saves. |
| `RerollDay` | `(day: date) -> DailySuggestion` | Loads the day, builds the context from its saved weather and appointments (no new fetch, so all rounds share one context) plus the current wardrobe and history, calls the curator, `reroll`, saves. |
| `RenderDayImages` | `(day: date) -> None` | Idempotent. For each outfit of the current round whose `OutfitKey` has no image in the store, loads the items' photos, renders and stores the image. A failed render is logged and left for the next run. |
| `ChooseOutfit` | `(day: date, index: int) -> DailySuggestion` | Loads, `choose`, saves. |
| `RecordWornOutfit` | `(day: date, item_ids: Sequence[ItemId]) -> DailySuggestion` | Loads the items, `Outfit.compose` (retired items allowed here: it records the past), `wear`, saves. No image is rendered for it. |
| `AddItem` / `ReviseItem` / `RetireItem` | wardrobe edits | `AddItem` takes the item fields and a photo, which is required; `ReviseItem` may take a new photo. Each stores the photo first, then saves the item with its `PhotoRef` (an orphaned photo after a failure is harmless). |
| `GetOutfitImage` | `(key: OutfitKey) -> ImageData \| None` | For the UI to show an image or a placeholder. |

The view the UI needs for a day (current outfits with their items and `OutfitKey`s, chosen index or other worn outfit, weather, appointments) is assembled by `CurateDay`'s caller from the suggestion plus `WardrobeRepository.get_many`. If that becomes repetitive, add a read-only `GetDayView` use case rather than putting the joining in the routes.

## 5. Adapters and composition root

```
src/outfit_planner/
  domain/            wardrobe.py outfit.py context.py suggestion.py curation.py errors.py
  application/       ports.py curate_day.py reroll_day.py render_day_images.py wear.py wardrobe.py
  adapters/
    inbound/
      web/           routes: today, re-roll, choose, record worn outfit, wardrobe CRUD with photo upload, image and photo by key
      scheduler/     daily job: CurateDay(today) then RenderDayImages(today)
    outbound/
      persistence/   WardrobeRepository, SuggestionRepository (DB rows <-> domain)
      weather/       Open-Meteo WeatherProvider
      calendar/      ICS-feed AppointmentSource
      imaging/       BFL FLUX.2 [pro] OutfitImageGenerator (prompt template, API client)
      storage/       ImageStore and ItemPhotoStore (filesystem or object storage)
      curation/      later: an LLM-backed OutfitCurator
  bootstrap.py       composition root: reads config, builds adapters, wires use cases
tests/
  fakes.py           in-memory implementation of every port
  domain/ application/ adapters/
```

Flows:
- **Daily job** (shortly before the user's morning, in their time zone): `CurateDay(today)`, then `RenderDayImages(today)`.
- **User opens today**: the route calls `CurateDay(today)`, which is a fast read on a normal day and curates if the job did not run. It returns the day immediately and starts `RenderDayImages(today)` in the background if images are missing. Images are fetched by `OutfitKey`; the UI shows a placeholder until one exists.
- **User wants three new outfits**: `RerollDay(today)`, then `RenderDayImages(today)` in the background. Refused once something is worn.
- **User picks an outfit**: `ChooseOutfit(today, i)`. **User wore something else**: `RecordWornOutfit(today, item_ids)`. Either way, tomorrow's `CurateDay` sees `worn` and `rejected` through `SuggestionRepository.recent`.

## 6. Invariants and where they are enforced

| Invariant | Enforced by |
| --- | --- |
| Each round has exactly three distinct, valid outfits | `DailySuggestion.start` / `reroll` |
| A re-roll offers no outfit already offered that day | `DailySuggestion.reroll` |
| No re-roll after something is worn | `DailySuggestion.reroll` |
| At most one worn outfit per day | `DailySuggestion.worn` is the single field |
| Suggested outfits use only active items in the collection | `start` / `reroll` resolve candidate ids against `ctx.wardrobe` |
| Every item has a photo | `ClothingItem.photo` is required; `AddItem` needs one |
| An outfit is wearable (top+bottom or one-piece, shoes, ≤1 outerwear) | `Outfit.compose` |
| One suggestion per day | `SuggestionRepository.save` upserts by day; `CurateDay` returns the existing one |
| An image matches the items (and photos) it shows | `OutfitKey` includes item revisions; a new photo bumps the revision |
| History stays readable after an item is removed | items are retired, never deleted |

## 7. Decisions

- **Single user** (decided 2026-12-17). There is no `UserId` in the domain, the ports or the stored data. The user's location and time zone are app configuration. Supporting several users later would mean adding a `UserId` to every port and to `DailySuggestion`, plus a data migration.
- **Rule-based curation first** (decided 2026-12-17). `RuleBasedCurator` in the domain is the only curator for now. An LLM curator may come later as an adapter in `adapters/outbound/curation/`, implementing the same `OutfitCurator` port, with no change to the use cases.
- **Re-roll, keeping rejected outfits** (decided 2026-12-17). The user can ask for three new outfits until something is worn that day. Each re-roll adds a round; earlier rounds are kept and count against those outfits when learning taste.
- **Record outfits worn outside the suggestions** (decided 2026-12-17). The user can record any valid outfit from the wardrobe as what they wore. It replaces the chosen suggestion as the day's taste and variety signal.
- **Item photos are required** (decided 2026-12-17). Every item has a photo, and the image adapter passes the photos to the model as reference images, so the generated outfit looks like the user's own clothes. This rules out text-only image models for the generator adapter.

### Stack (decided 2026-12-17)

- **Tooling:** uv, pytest, ruff, pyright. Commands are in `AGENTS.md`.
- **Weather: Open-Meteo.** No key. The adapter is configured with the user's coordinates and time zone and maps the daily forecast (min/max temperature, precipitation probability, wind, weather code) to `DailyWeather`.
- **Appointments: ICS feed URL.** The adapter fetches the private iCal link, expands recurring events, and returns the day's events in the user's time zone. `dress_code` is `None` unless the event text marks it; the curator infers it otherwise.
- **Outfit images: Black Forest Labs API, FLUX.2 [pro].** FLUX.2 accepts several reference images (BFL documents up to 10; some hosts allow fewer). The adapter sends the item photos as references with a prompt built from the item descriptions. If an outfit has more items than the endpoint accepts, it leaves out accessory photos first and describes those items in text only. The API runs asynchronously and returns a temporary result URL, so the adapter polls and downloads the image at once; nothing outside the adapter sees BFL URLs. The API key is a secret given to the composition root, never stored in the repository.
- **Not decided yet, on purpose:** the web framework and UI, and the database. The domain, the application layer and the outbound adapters above can be built and tested first with the in-memory fakes in `tests/fakes.py`.
