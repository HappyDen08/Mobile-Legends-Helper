# MLBB Assistant

An assistant for Mobile Legends: Bang Bang. An Android overlay sends
screenshots of the game to a Python backend. The backend works out which
screen it is (draft, in-match scoreboard, end-of-match table, profile stats),
reads its state with computer vision, keeps the player's match history and
gives advice: which hero to pick, which item to buy next, and a review of the
match once it ends. The same backend also runs a Telegram bot.

A personal project. It is not affiliated with or endorsed by Moonton.

## What it does

**Draft.** Recognises the ten picks and the bans, whose turn it is and which
lane each ally goes to. It then recommends heroes for the player's lane.

**In the match.** Reads the scoreboard: heroes, K/D/A, gold and the six items
of every player. It then suggests the next item against the enemy builds.

**After the match.** Reads the end-of-match table, groups the screenshots into
games, and keeps per-hero stats. Claude writes a review of the game: draft,
build, play and a few things to try next time.

**Profile.** Reads the player's per-hero statistics cards.

## How it works

```
Android overlay ──screenshot──▶ POST /api/frames
                                   │
                                   ├─ screen type (layout anchors + OCR)
                                   ├─ draft / scoreboard / end table / stats parser
                                   ├─ observation stored in Postgres
                                   └─ advice ──▶ formula ranks candidates
                                                └─ Claude picks among them
```

**Hero recognition.** Portrait crops go to two models that vote together:
- a fine-tuned EfficientNet-B0, trained on the game's portraits plus real
  draft crops with a separate holdout set;
- CLIP ViT-L/14, matched against a bank of hero embeddings.

Small icons (lanes, items, spells, bans) use multi-scale template matching.
Numbers and titles use Tesseract.

**Draft advice.** A formula scores heroes from:
- counters and synergies (Moonton's public statistics);
- the meta (pro tournaments);
- the player's own history.

Claude Opus then chooses among the top candidates. A JSON schema keeps it
inside that list. When the model is unavailable, the formula's answer is
returned and labelled as such.

**Item advice.** A rule-based build engine proposes candidates and Claude
Haiku picks one against the enemy items.

**Match review.** Claude Sonnet reviews the game with structured output. The
review is cached per game, and paid calls have per-account and daily caps.

**Match history.** Games are rebuilt from a noisy stream of screenshots:
- frames are grouped into games;
- several frames vote on each value;
- the end table is cross-checked against the last scoreboard.

Every recognition threshold in the code is measured on real frames, and the
docstrings say on how many.

## Layout

```
app/
  api/        FastAPI: mobile API (frames, games, reviews), draft API, health
  bot/        Telegram bot (aiogram): handlers, middlewares, keyboards
  services/   recognition, advice, match history, Claude calls
    cv/       draft parser, layout anchors, CLIP/EfficientNet matchers, OCR
    analytics/ counter and synergy matrices, recommender
  db/         SQLAlchemy models and repositories
  admin/      admin panel (sqladmin)
  config/     settings from the environment
  migrations/ Alembic
  seeds/      loaders for heroes, items, builds, counters, meta
  scripts/    data downloads, embedding builds, model training, labelling
android/      Kotlin client: overlay button, screen capture, history screens
tests/        pytest
```

## Running

The repository holds code only. Not included:
- game art (hero portraits and icons, item and lane icons) and the models
  trained on it (`assets/`, `models/`);
- datasets taken from third-party sites (`data/`);
- screenshots of real games, which show other players' nicknames.

The scripts in `app/scripts` and `app/seeds` rebuild what they can from public
sources.

```bash
cp .env.example .env    # bot token, Postgres, Anthropic key, admin login
make recreate           # build and start the bot, API and Postgres
make seed               # heroes and items
make test
```

The API listens on port 8000. The admin panel at `/admin` is on only when
`ADMIN_USERNAME`, `ADMIN_PASSWORD` and `ADMIN_SECRET_KEY` are set.

The Android client builds with JDK 17:

```bash
cd android && ./gradlew assembleDebug
```

## Mobile API

The phone authenticates with a bearer token from `POST /api/devices`.

| Method | Path | |
|---|---|---|
| POST | `/api/frames` | send a screenshot, get the screen type and advice |
| GET | `/api/games` | match history; `hero`, `sort`, `limit`, `offset` |
| GET | `/api/games/{id}` | one game: players, bans, timeline, review |
| POST | `/api/games/{id}/review` | ask for the match review |
| GET | `/api/hero-stats` | per-hero stats from the profile cards |
| GET | `/api/hero-games` | per hero from tracked games: wins, losses, lanes, items |

## Stack

Python 3.12, FastAPI, aiogram, SQLAlchemy (async) + Postgres, PyTorch,
open_clip, OpenCV, Tesseract, Anthropic API, Docker; Kotlin for Android.
