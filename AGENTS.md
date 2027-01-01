# curator agent guide

Review pages for the weekly Radarr and Sonarr cleanup. `README.md` covers what it does and how to run
it; this file holds what the code does not say.

Unlike the other apps it runs no sweep and sends no mail; its only alerts are about its own
allow-list read: see "Different from the other apps".

- Phase 1: the engines (planner, judge, executor) still run elsewhere as scheduled jobs. Their
  `report` step POSTs a signed review document per library to `/publish/{library}`; this app keeps
  every one and draws the pages from them. The contract is the engine's `review.py` (`build`,
  `sign`, `publish`); `document.py` here is the validating side. Version 2 adds an optional
  `summary`; every field in it stays optional. A `kept` entry may offer `keep` as well as
  `delete`: the judge keeps for a year, so its Keep is labelled Keep forever.
- Layout: `document.py` (validation, pure), `ingest.py` (document into tables), `buttons.py` (the
  only tag writes), `arr.py` (the only network code, sent through fieldkit's `net.request`), `allow.py` (allow list), `views.py`
  (what the pages and the phone show), `text.py` (its wording), `web.py` and `templates/` (pages),
  `api.py` and `records.py` (the phone), `reports.py` (the Reports page's figures; fieldkit draws
  them and sends the phone the same), `posters.py`, `db.py` (schema),
  `migrate.py` (opens the database and brings an older one up to date).
- One at a time: `/review` asks about the first title in a list that still needs an answer
  (`review.py`; lists are `due`, `later`, `kept`). Keep and Delete instead go through
  `buttons.week`, so they are This week's own presses. A pass and a put-off change no tag and are
  kept in `reviews`: a pass stands while the list means the same for the title (a new
  proposal date is not a new question; a list that means otherwise drops the pass at ingest), a
  put-off for the document it was made on. A tag added from any
  page clears the title's mark.
- Order: once a library has 40 answers, 5 of them keeps, a review list asks about the deletions
  most likely to be kept first (`doubt.py`, a small naive Bayes over votes, score and genres,
  learnt from `lists.answers` on every load). It only orders, and adds one line to the card: how
  many of the answered titles most like this one were kept. Its own number is never shown.
- API: `api.py` serves `/api/v1` to the phone app. It builds nothing of its own: an endpoint
  takes the view its page takes (`week_view`, `review.queue`, `lists.deleted`) and the pages'
  formatters, and a press goes through `review.press`. Change what a page shows in that shared
  code, never in `api.py` alone. A field once released is kept; add, do not rename.
  The server sends the words the phone shows, with a tone (`review.badge`, `review.outlook`,
  `review.said`, `lists.deleted_badge`); the phone words nothing itself. Each answer the phone
  reads has a fixture in `tests/fixtures/phone/`, held equal to its route by `tests/test_phone.py`
  (the Reports answer by `tests/test_reports.py`);
  write them again there and copy them to curator-ios when an answer changes.
  `/api/v1/answers/{library}` is the one endpoint the phone does not use: the judge job reads it
  before each run (`lists.answers`), and the cluster's network policy opens that path to it by
  name, so its path must not change.
- The phone's allow list, engine runs and title history are in `records.py`, drawn from the same
  `views.py` as `/allow`, `/runs/engines`, `/run` and `/title`. `tests/test_records.py` looks for
  each of their labels on the page and the page's on the phone, so change the template and
  `records.py` together.
- Posters: `/poster/{library}/{id}` fetches a title's poster from its service once and keeps it
  under `posters/` in the data directory, so a title that has left the library still shows one.
  The IMDb ID comes from the library read into `links`, which is never cleared for the same
  reason. The look is the shared design in fieldkit (`fieldkit/design/`, `DESIGN.md` there); Curator has no style sheet of its own.
- Deployed on the home cluster as `curator`, which alerts on
  `curator_last_document_timestamp_seconds` from `GET /metrics`. The cluster runs the image of the
  latest `v*` tag: a merge to `main` deploys nothing until a tag is pushed and the pin PR merges.
  `deploy/release.sh <version> --yes` tags, waits for the image and opens that PR.
- Before pushing: `python -m pytest -q`, then black, isort, flake8, pylint, ruff and mypy with the
  configs in `.github/linters/` (super-linter runs the same).

## Different from the other apps

Curator does not sweep and sends no mail: the engines publish to it and tell Luke themselves.
Its alerts are fieldkit's three about a run, here the allow-list read (`allow.refresh_all`):
at once when a read crashes, one quiet alert when reads read nothing, and one when a library
has gone unread for three days. They go to the phone app and to `APPRISE_URLS` when set. A
crash names the error's type only, and one that keeps happening is said again at most once a
day until a read works. A read that read neither library says how many failed, never a
service's own error. One library failing is a partial read and sends nothing until its third
day; that alert names it as `allow.SHOWN` does, "Radarr (films)" or "Sonarr (TV)", while the
ledger and the Runs pages keep `film` and `tv`. The Runs page has each error.
fieldkit's `APP.md` ("An app that does less, or more") allows a run command named for what it does (`refresh`, the allow-list read; the Runs page calls it a
read). Two things it does not cover are on purpose:

- **The last-success gauge is `curator_last_document_timestamp_seconds`**, when each library's
  newest document arrived, not the ledger's last delivering run. That is what the cluster
  alerts on: a week with no document is the fault worth waking for. The ledger holds only the
  allow-list reads, which the Runs page and `/api/v1/status` show; `allow_refresh_ok` says
  whether each library's latest read worked.
- **`metrics.mount` is given no schedule**, so `/metrics` has no
  `fieldkit_schedule_interval_seconds`. The shared late rule sets that interval against the
  last success; here that would be the six-hour read against a weekly document.

Settings other than `CURATOR_*` are `RADARR_*` and `SONARR_*`, the names the engines use.

## Tell fieldkit what you build

When a change adds or alters something that does not come from fieldkit (a page part, a mail
part, a helper, an API shape, an alert, how a scheduled run behaves; on the phone a view, a
modifier or a setting), open an issue before you merge:

- server or web or mail: `gh issue create -R LukeEvansTech/fieldkit --label from-app`
- phone: `gh issue create -R LukeEvansTech/fieldkit-ios --label from-app`

Title: `<app>: <what it is>`. Body: what it does, the pull request, and which other apps could
use it. Do not wait for an answer; merge as usual.

fieldkit is a public repository: no personal data, prices, customer names or cluster internals
in the issue.

Not needed for wording, prompts, sources, version pins, or a fix inside logic only this app has.

## Review rules

- **Only two tags, only through the services' APIs.** `arr.TagClient` refuses any label but
  `cleanup-keep` and `cleanup-eligible`. Never add a write path that deletes, touches `keep`, or
  writes to the engines' state. The tags are the decision; the next plan reads them.
- **A This week button acts only on the latest document.** Only IDs it lists, only the `actions`
  it offers for that ID, and only with a form token drawn from that document.
- **A page's form must work in a browser, not only in the tests.** The cross-site check
  (fieldkit's `guard.same_origin`, on every route) reads `Origin` and `Sec-Fetch-Site`, which the
  test client does not send; a referrer policy that blanks `Origin` once refused every press.
  Press a new form in a real browser before shipping.
- **Only named hosts are answered** (`guard.HostGuard`): the host of the public URL and those in
  `CURATOR_ALLOWED_HOSTS`. The judges post to the in-cluster service name, so the deployment must
  list it there or every publish is refused with 400. With neither set, only the localhost names
  are answered.
- **Undo removes only what this app added.** A tap is recorded after the service confirms the tag
  (read back, since the editor endpoint acknowledges before acting). A tag already set elsewhere
  is left alone and never becomes undoable.
- **All document and service text is untrusted.** Autoescape stays on; never `| safe`,
  `Markup` or a raw string into HTML. The pages run only the shared design script,
  served from this app's own address, no inline script, and load nothing from elsewhere (the content security policy in `web.py` enforces it). Only `/reports` may set a style attribute: the shared Reports page sizes its bars and places its chart marks with one. A poster is served from this app's own
  address, only when it is small and starts with an image's bytes; the service's word for its
  type is not used. IMDb is a link, never a load, and carries no referrer.
- **Publish checks run in this order:** known library, key configured, size, signature
  (constant time, before parsing), then validation. Every accepted document is kept as received;
  an older one never replaces a newer one.
