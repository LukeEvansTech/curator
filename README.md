# curator

Review pages for a weekly Radarr and Sonarr library cleanup. An engine plans, an LLM judge proposes
keep or delete with a reason, and an executor acts after a one-week review window. A title the
judge keeps is held for a year and then judged again; only a person (Keep forever) or the rating bar
keeps a title for good. Curator keeps every run and verdict the engines publish, shows what goes at
the next run, and lets a person overrule the judge with one tap.

## How it works

```text
engine report step ─▶ POST /publish/{film|tv}   signed JSON review document (version 1 or 2)
                   ─▶ kept as received, then read into runs, titles, verdicts and actions
This week (/)      ─▶ Keep, Keep forever: cleanup-keep; Delete instead: cleanup-eligible; Undo removes it
Allow list         ─▶ read from Radarr and Sonarr every 6 hours; add or remove cleanup-keep
next weekly run    ─▶ the engine's plan reads the tags
```

- **Publishing.** `X-Curator-Signature: sha256=<hex>` is HMAC-SHA256 over `library + "\n" + body`,
  keyed with that library's API key (Radarr's for `film`, Sonarr's for `tv`). An unknown library,
  a bad signature, a body over the size cap, an unknown `version` or a malformed document is
  refused and listed on Ops. A document older than the one held is refused; a retry of one already
  held answers 200.
- **Writes.** Only the two tags above, only through the services' APIs. It never deletes, never
  touches `keep`, and never writes to the engines' state.
- **Empty library reads.** If Radarr or Sonarr returns no titles while Curator has a cached list,
  an open Undo or a removal awaiting confirmation for that library, the read fails for that
  library. Curator keeps the list and presses until it gets a non-empty read. A new library
  with no presses can start empty.

## Pages

| Page                            | Shows                                                                                 |
| ------------------------------- | ------------------------------------------------------------------------------------- |
| `/`                             | Per library: totals, Going, Needs you, Later, Being kept for a year, Deleted last run |
| `/review`                       | One title at a time: Keep, let it go or decide later, until the list is answered      |
| `/runs`                         | Every read of the allow list from the services, and the Read now button               |
| `/runs/engines`, `/run/{l}/{r}` | Every engine run: counts, plan funnel, judge batches, tokens and cost, digest, JSON   |
| `/title/{library}/{id}`         | One title: facts, every verdict, what was done, button presses, service link          |
| `/allow`                        | Protected titles and why (rating bar, `keep`, `cleanup-keep`); search to add one      |
| `/deleted`                      | What went, largest first, and what a restore needs                                    |
| `/ops`                          | Last document per library, refused publishes, tags in the services, refresh           |
| `/reports`                      | Space freed, presses against the judge, the library by genre, rating and decade       |
| `/poster/{library}/{id}`        | A title's poster, fetched from its service once and kept; `?w=500` is the large one   |
| `/health`, `/metrics`           | Liveness; `curator_last_document_timestamp_seconds{library}` and more                 |

## API

JSON for the phone app, under `/api/v1`. Each endpoint is drawn from the view its page is drawn
from and worded by the same formatters, so the page and the phone say the same thing.
`GLOSSARY.md` defines the words used.

Curator has no login. For remote use, route every page and phone API request through a gateway
that signs the user in. Block direct access to the application port from user networks. Restrict
`/health` and `/metrics` to monitoring clients, signed `/publish/{library}` requests to the publishers
and `/api/v1/answers/{library}` to the judge jobs.

| Endpoint                                  | Page            | Gives                                                                            |
| ----------------------------------------- | --------------- | -------------------------------------------------------------------------------- |
| `GET /api/v1/week`                        | `/`             | Per library: headline, notices, `token`, and the Going, Needs you, Later lists   |
| `GET /api/v1/review?scope=due`            | `/review`       | One list in the order it is asked, its tally, and what each other list has left  |
| `POST /api/v1/act`                        | `/review`       | One press; answers with the title's library as it now stands                     |
| `GET /api/v1/deleted?library=&q=&page=1`  | `/deleted`      | A page of 100, largest first, with the totals; `q` searches every page           |
| `GET /api/v1/answers/film`                | none            | Titles kept against a deletion proposal and titles let go, for the judge         |
| `GET /api/v1/status`                      | `/runs`         | The app, its version, and how the allow-list refresh is going                    |
| `GET /api/v1/runs?page=1`                 | `/runs`         | The allow-list refreshes, newest first                                           |
| `GET /api/v1/allow?library=&q=&show=`     | `/allow`        | The allow list, those added by hand first; `show=all` searches the whole library |
| `POST /api/v1/allow`                      | `/allow`        | Add or remove `cleanup-keep` on one title; answers with the title as it now is   |
| `GET /api/v1/engine-runs?library=`        | `/runs/engines` | The engines' weekly runs, newest first                                           |
| `GET /api/v1/engine-runs/{library}/{key}` | `/run`          | One run: its counts, its plan and judge, what it took and its digest             |
| `GET /api/v1/titles/{library}/{id}`       | `/title`        | One title: how it stands, its verdicts, what was done to it and its taps         |
| `GET /api/v1/reports`                     | `/reports`      | The Reports page's sections: tiles, bars and charts, each with its note          |

Status, runs, errors and lists have the shapes fieldkit's `api` module gives every app: an error is
`{"error": "..."}`, and a list is `items`, `page`, `pages`, `per_page` and `total`. The deleted list
also carries `rows`, `count` and `truncated`, the names the first phone app reads.

A press is JSON: `{"library": "film", "id": 101, "action": "keep", "token": "<that library's token>"}`.
`action` is one a title's `buttons` offers: `keep`, `delete`, `undo`, `pass`, `later` or `unmark`.
An allow-list press is `{"library": "film", "id": 101, "action": "add"}`, or `remove`; it can put on or
take off `cleanup-keep` and no other tag.
A refusal answers `{"error": "..."}` with the status the page would give. A press a browser
sends from another site's page never reaches the API: it is refused with 403. Paths in a
reply (`poster`, `page`) are relative to the server.

## Run it

For local use, keep the port on loopback as in the Docker example below. The Python `serve`
command listens on all interfaces, so block incoming connections from other machines before
running it locally. The host settings control which names the app answers.

```sh
uv venv -p 3.15 .venv && uv pip install -p .venv -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m pytest -q
CURATOR_DATA=data .venv/bin/python -m curator import film tests/data/film-v1.json
CURATOR_DATA=data .venv/bin/python -m curator import tv tests/data/tv-v2.json
CURATOR_DATA=data .venv/bin/python -m curator serve   # http://localhost:8080
```

Every title shows its poster and links to its IMDb page; both open IMDb in a new tab. Without
Radarr and Sonarr configured the pages render, say the live tags could not be read, and show a
placeholder for every poster.

Docker, answering on this machine only:

```sh
docker build -t curator .
docker run --read-only -v curator:/data -p 127.0.0.1:8080:8080 \
  -e CURATOR_PUBLIC_URL=http://localhost:8080 curator
```

The image runs as uid 65532. Behind a gateway, set `CURATOR_PUBLIC_URL` to the address the gateway
serves. With neither it nor `CURATOR_ALLOWED_HOSTS` set, the app answers only under `localhost`,
`127.0.0.1` and `::1`; `/health` and `/metrics` answer under any name.

## Configuration

| Variable                     | Default         | Description                                                           |
| ---------------------------- | --------------- | --------------------------------------------------------------------- |
| `CURATOR_DATA`               | `data`          | Directory for `curator.db`.                                           |
| `RADARR_URL`                 | none            | Radarr API base URL.                                                  |
| `RADARR_API_KEY`             | none            | Radarr API key; also the key `film` documents are signed with.        |
| `SONARR_URL`                 | none            | Sonarr API base URL.                                                  |
| `SONARR_API_KEY`             | none            | Sonarr API key; also the key `tv` documents are signed with.          |
| `RADARR_LINK_URL`            | none            | Radarr web UI base URL for "Open in Radarr" links. Empty: no link.    |
| `SONARR_LINK_URL`            | none            | Sonarr web UI base URL for "Open in Sonarr" links. Empty: no link.    |
| `CURATOR_PUBLIC_URL`         | none            | Base URL of the pages. Its host is one the app answers to.            |
| `CURATOR_ALLOWED_HOSTS`      | none            | Other hosts it answers to, comma-separated. Neither set: localhost.   |
| `CURATOR_TZ`                 | `Europe/London` | Timezone for dates on the pages and the refresh cron.                 |
| `CURATOR_ALLOW_SCHEDULE`     | `23 */6 * * *`  | Cron for reading the allow list from the services.                    |
| `CURATOR_RECYCLE_DAYS`       | `14`            | Days a deleted file stays in the services' recycle bin.               |
| `CURATOR_STALE_DAYS`         | `8`             | A document this many days old is shown as stale.                      |
| `CURATOR_PRICE_IN_PER_MTOK`  | `4.0`           | Judge input price, US dollars per million tokens, for cost estimates. |
| `CURATOR_PRICE_OUT_PER_MTOK` | `20.0`          | Judge output price, US dollars per million tokens.                    |
| `CURATOR_MAX_PUBLISH_BYTES`  | `16777216`      | Largest document accepted.                                            |
| `APPRISE_URLS`               | none            | Channels for the alerts about the allow-list read. Empty: phone only. |
| `APNS_KEY_ID`                | none            | Apple push key ID. With the three below, alerts reach the phone.      |
| `APNS_TEAM_ID`               | none            | Apple team ID.                                                        |
| `APNS_PRIVATE_KEY_B64`       | none            | The push signing key, base64 of its PEM text.                         |
| `APNS_TOPIC`                 | none            | The phone app's bundle ID, `com.codelooks.curator`.                   |
| `APNS_KEEP_DAYS`             | `90`            | Days a phone is kept without the app being opened. `0`: always.       |
| `PORT`                       | `8080`          | Listen port.                                                          |

A phone that has not opened the app for `APNS_KEEP_DAYS` days is dropped at the next alert and
registers again when it is opened. Run `python -m curator push-phones` to see the first eight
characters of each token, the environment and when the phone last registered. Run
`python -m curator push-forget DEVICE` with a listed prefix to remove a single matching phone.
If several match, none is removed.
