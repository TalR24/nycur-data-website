# Duty Calls

Source of the browser game at https://data.nycuriosity.com/games/duty-calls/. The player runs one City agency from 2014 to 2026 on real laws from the NYC Council Duties Tracker with a fixed staff. The staff number is a game rule.

Rebuild (from the `data_website` root): `python3 pipeline/duty_calls/build_game.py`

`games/duty-calls/index.html` is generated. Never edit it by hand: change `build_game.py` or `game_logic.js` and rebuild. The header, footer and chrome CSS come from `games/index.html`, so rebuild after changing them. The data comes from `tools/legislation/implementation/data/obligations.json`.

`pipeline/duty_calls/short_titles.json` is optional: `{"<matter_id>": "short title"}`, at most 30 characters, no trailing ellipsis. A folder face shows the short title in full, and a law without one shows the first words of its title. The build prints how many laws lack one. `DUTY_CALLS_SHORT_TITLES` points the build and the test at another file.

Test: `node pipeline/duty_calls/test_game_logic.js` (run after a build). Keys in the game: Tab and Enter staff a law, P pauses, M mutes. Demo: add `?demo=DOT:normal:2019` or `?demo=DOT:hard:end` to the page URL.

## Build only from the committed tracker file

Other jobs edit `tools/legislation/implementation/data/obligations.json` in the working tree before they publish it. Build and test against the committed copy so the game never shows counts the live tracker does not:

```bash
git show HEAD:tools/legislation/implementation/data/obligations.json > /tmp/obligations_committed.json
DUTY_CALLS_DATA=/tmp/obligations_committed.json python3 pipeline/duty_calls/build_game.py
DUTY_CALLS_DATA=/tmp/obligations_committed.json node pipeline/duty_calls/test_game_logic.js
```

The page embeds the data, so it is rebuilt whenever the tracker file is published: `.github/workflows/rebuild_duty_calls.yml` runs on a push that changes `obligations.json` or this folder, after the monthly refresh workflow finishes, every Monday at 12:30 UTC, and by hand. It builds from the checked-out main branch and commits the page only when the tests pass and the page changed.

## Leaderboard

Server: `https://games-api.nycuriosity.com` (source and API in the premium repo, `games_worker/`). The build writes, besides the game page:

- `games/duty-calls/data.json`: `{"data_version", "logic_version", "agencies"}`. `agencies` is the same list the page embeds. The server replays each posted game against this file. The page still plays from its inline copy.
- `games/duty-calls/leaderboard/index.html`: the public boards.

`logic_version` is the first 12 hex of the sha256 of `game_logic.js`. `data_version` is the first 12 hex of the sha256 of `agencies` as canonical JSON (sorted keys, no spaces). The page embeds both and sends them with a score.

**After changing `game_logic.js`, re-run the `deploy_games_worker` workflow in the `nycur-data-premium` repo.** Until then every score answers `updating` and nothing posts.

### Responses the end screen handles

`POST /scores` is sent as `application/json` (any other content type answers 415).

- 201: `name_pending` true adds that the name will appear after review.
- 409 `updating`: the server is behind. The form stays usable so the same game can be posted again later.
- 409 `stale_page`: the page is old. The player is told to reload and play again.
- 409 `duplicate`: this game is already on the board.
- Any other 409 is shown as `updating`. 429, a refused name, and every other failure have their own messages.

The leaderboard page shows `name` as sent (a name awaiting review arrives as `Player 1234`) and gives up on the request after 10 seconds.

### Move log

While a game is played, every change goes through `applyMove` in the page script: `["s", lawId]` (staffed from the belt or the Pile panel), `["x", lawId]` (Stop), `["n"]` (a year closes by clock, fast-forward or Next year). Refused clicks are not recorded. A new way to change the game state must go through `applyMove`, or the server's replay will not match.

The end screen offers to post only a game played with the clock on, and never the `?demo=` shortcut. The page checks a name's length and characters (2 to 20, at least 2 letters, Latin letters only) before sending; the blocked-word list is applied by the server only.
