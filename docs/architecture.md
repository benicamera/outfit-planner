# Architecture

Status: proposed design, before any code. Framework, database, package manager and providers are still open (see `AGENTS.md`); nothing here depends on them.

## 1. What the system touches

| System | Direction | Nature | Owner of the state |
| --- | --- | --- | --- |
| Clothing collection | read/write | user-maintained, changes rarely | wardrobe repository |
| Daily suggestions + the user's choice | read/write | one record per day | suggestion repository |
| Weather | read | external, can fail | none (snapshotted into the suggestion) |
| Appointments | read | external or manual, can fail | none (snapshotted into the suggestion) |
| Curation (picking outfits) | compute | rules now, maybe an LLM later | none (pure function of its input) |
| Image generation (FLUX, …) | compute | external, slow (seconds), costs money, can fail | none |
| Generated images | read/write | bytes, reusable across days | image store |
| Time | read | "today" in the user's time zone | clock |

Triggers: a daily scheduler ("every day there are three outfits") and the web UI (user opens today, picks an outfit, edits the wardrobe).

## 2. Two shapes considered

### Shape A: one pipeline use case

`GetTodaysOutfits` loads wardrobe, history, weather and appointments, calls a domain `curate()` function, calls the image generator for each outfit, saves the outfits, and returns them. A separate `OutfitHistoryRepository` records the outfit the user chooses.

Problems:
- **Two owners for one fact.** The offered outfits live in the suggestions store and the chosen outfit in a second history store. They can disagree, and the "offered but not chosen" signal (useful for taste) is in neither.
- **Curation and rendering are fused.** The request blocks for several image generations; one failed render fails the whole day or leaves a half-saved state.
- **Curation can't be swapped.** Moving from rules to an LLM means editing the use case, and nothing stops an LLM from inventing items that aren't in the wardrobe.
- **Images are regenerated** every time the same outfit comes up again.

### Shape B (chosen): a day aggregate, a curator port, images keyed by content

- `DailySuggestion` is the **only** record of what was offered on a day, the context it was curated in, and what the user chose. History is "past `DailySuggestion`s"; there is no separate history store.
- Curation sits behind an `OutfitCurator` port that only **proposes ranked candidates**. The domain decides what counts as a valid day (exactly three distinct outfits, built only from active wardrobe items, each complete). A rule-based curator (pure, in the domain) and a future LLM curator (an adapter) plug in the same way, and a candidate that names a missing item is dropped.
- Images are **content-addressed** by an `OutfitKey` (the outfit's item ids and revisions). The image store owns them; `DailySuggestion` stores no image state. The same outfit on a different day reuses its image, and editing an item changes the key, so a stale image is never shown.
- Curating a day and rendering its images are **two idempotent use cases**. A failed render leaves that outfit without an image until a retry; the day itself is already saved.

Shape B wins on the three criteria: each piece of state has one owner (suggestions → suggestion repo, images → image store, items → wardrobe repo); each task has one way to do it (one path to create a day, one to render, one to choose); and callers know least (the UI never sees provider URLs, prompts or how curation works).

## 3. Domain (`outfit_planner.domain`, standard library only)

```python
# wardrobe.py
ItemId = NewType("ItemId", str)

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
    retired: bool = False         # retire, never delete: history refers to items

    def revise(self, **changes) -> "ClothingItem": ...  # returns revision + 1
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
    value: str                    # sha256 over sorted (item_id, revision)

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
@dataclass(frozen=True)
class DailySuggestion:
    day: date
    outfits: tuple[Outfit, Outfit, Outfit]
    weather: DailyWeather | None                # the context it was curated in,
    appointments: tuple[Appointment, ...] | None  # kept so taste can be learned per context
    chosen: int | None = None                   # index into outfits

    @staticmethod
    def from_candidates(ctx: CurationContext, candidates: Iterable[Sequence[ItemId]]) -> "DailySuggestion":
        """Takes the first three candidates that resolve to items in ctx.wardrobe,
        compose into a valid Outfit and are distinct. Raises NotEnoughOutfits otherwise."""

    def choose(self, index: int) -> "DailySuggestion": ...   # may be changed during the day
    @property
    def chosen_outfit(self) -> Outfit | None: ...
```

```python
# curation.py: default curator; satisfies the OutfitCurator port structurally
class RuleBasedCurator:
    def propose(self, ctx: CurationContext) -> Iterable[Sequence[ItemId]]:
        """Enumerates valid combinations and ranks them by a score:
        - weather fit: warmth vs. temperature, waterproof/outerwear vs. rain;
        - occasion fit: every item covers the strictest dress code of the day
          (appointments without one are classified by keyword);
        - taste: similarity to recently chosen outfits, penalty for offered-but-not-chosen;
        - variety: penalty for items worn in the last few days, none for an outfit worn yesterday.
        Yields candidates best first; DailySuggestion picks the three it keeps."""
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
class GeneratedImage:
    data: bytes
    media_type: str

class OutfitImageGenerator(Protocol):
    def render(self, items: Sequence[ClothingItem]) -> GeneratedImage: ...  # prompt-building lives in the adapter

class ImageStore(Protocol):
    def get(self, key: OutfitKey) -> GeneratedImage | None: ...
    def put(self, key: OutfitKey, image: GeneratedImage) -> None: ...

class Clock(Protocol):
    def today(self) -> date: ...                               # in the user's time zone
```

The user's location and time zone are configuration given to the weather adapter and the clock at the composition root; the domain never sees them.

Use cases (one class each, dependencies passed to `__init__`):

| Use case | Signature | Behaviour |
| --- | --- | --- |
| `CurateDay` | `(day: date) -> DailySuggestion` | Idempotent. Returns the saved day if there is one. Otherwise builds the `CurationContext` (weather or appointments become `None` when their source is unavailable), calls the curator, `DailySuggestion.from_candidates`, saves. |
| `RenderDayImages` | `(day: date) -> None` | Idempotent. For each outfit of the day whose `OutfitKey` has no image in the store, renders and stores it. A failed render is logged and left for the next run. |
| `ChooseOutfit` | `(day: date, index: int) -> DailySuggestion` | Loads, `choose`, saves. |
| `AddItem` / `ReviseItem` / `RetireItem` | wardrobe edits | Thin; validation lives in `ClothingItem`. |
| `GetOutfitImage` | `(key: OutfitKey) -> GeneratedImage \| None` | For the UI to show an image or a placeholder. |

The view the UI needs for a day (outfits with their items and `OutfitKey`s, chosen index, weather, appointments) is assembled by `CurateDay`'s caller from the suggestion plus `WardrobeRepository.get_many`. If that becomes repetitive, add a read-only `GetDayView` use case rather than putting the joining in the routes.

## 5. Adapters and composition root

```
src/outfit_planner/
  domain/            wardrobe.py outfit.py context.py suggestion.py curation.py errors.py
  application/       ports.py curate_day.py render_day_images.py choose_outfit.py wardrobe.py
  adapters/
    inbound/
      web/           routes: today, choose, wardrobe CRUD, image by key
      scheduler/     daily job: CurateDay(today) then RenderDayImages(today)
    outbound/
      persistence/   WardrobeRepository, SuggestionRepository (DB rows <-> domain)
      weather/       a WeatherProvider for the chosen API
      calendar/      an AppointmentSource (calendar API, or manual entry stored in the DB)
      imaging/       OutfitImageGenerator for FLUX (prompt template, API client); ImageStore (filesystem/object storage)
      curation/      later: an LLM-backed OutfitCurator
  bootstrap.py       composition root: reads config, builds adapters, wires use cases
tests/
  fakes.py           in-memory implementation of every port
  domain/ application/ adapters/
```

Flows:
- **Daily job** (shortly before the user's morning, in their time zone): `CurateDay(today)`, then `RenderDayImages(today)`.
- **User opens today**: the route calls `CurateDay(today)`, which is a fast read on a normal day and curates if the job did not run. It returns the day immediately and starts `RenderDayImages(today)` in the background if images are missing. Images are fetched by `OutfitKey`; the UI shows a placeholder until one exists.
- **User picks an outfit**: `ChooseOutfit(today, i)`. Tomorrow's `CurateDay` sees it through `SuggestionRepository.recent`.

## 6. Invariants and where they are enforced

| Invariant | Enforced by |
| --- | --- |
| A day has exactly three distinct, valid outfits | `DailySuggestion.from_candidates` |
| Outfits use only active items in the collection | `from_candidates` resolves candidate ids against `ctx.wardrobe` |
| An outfit is wearable (top+bottom or one-piece, shoes, ≤1 outerwear) | `Outfit.compose` |
| One suggestion per day | `SuggestionRepository.save` upserts by day; `CurateDay` returns the existing one |
| An image matches the items it shows | `OutfitKey` includes item revisions |
| History stays readable after an item is removed | items are retired, never deleted |

## 7. Decisions

- **Single user** (decided 2026-12-17). There is no `UserId` in the domain, the ports or the stored data. The user's location and time zone are app configuration. Supporting several users later would mean adding a `UserId` to every port and to `DailySuggestion`, plus a data migration.
- **Rule-based curation first** (decided 2026-12-17). `RuleBasedCurator` in the domain is the only curator for now. An LLM curator may come later as an adapter in `adapters/outbound/curation/`, implementing the same `OutfitCurator` port, with no change to the use cases.

## 8. Open questions (defaults in use until decided)

1. **Re-roll.** No way to ask for three new outfits yet. If wanted: a `RecurateDay` use case that replaces an unchosen day, and possibly keeps the rejected outfits as a negative taste signal.
2. **Wearing something not suggested.** Not recorded. If wanted, `DailySuggestion` gets an optional `worn: Outfit` that overrides `chosen` for taste.
3. **Item photos as image-model input.** `ClothingItem` has no photo yet. Models that take reference images (e.g. FLUX Kontext) would need a photo ref on the item and an `ItemPhotoStore` port.
