# DocWriter

Write with an agent that proposes its edits beside your text: [DocWriter](https://github.com/docwriter-org/docwriter)
(MIT) in a panel, where you and an agent of its own edit the same draft, the agent's edits proposed beside the text
until you accept them, with comment threads between you. One per folder it is opened on; a LaTeX draft builds to a
PDF shown beside it (pdflatex and synctex, where installed).

An app of [Galaxia](https://github.com/szeighami/Galaxia) (`app.toml`: what it is, its tools, what it may do). Its
backend is the Python package `galaxia_docwriter` (`python -m galaxia_docwriter.backend`), its panel `panel/`.

## Install

From Galaxia's Apps page, or:

```sh
ag apps install https://github.com/szeighami/galaxia-docwriter
```

Galaxia shows what the app may do and asks before it installs it.

## Develop

A venv with Galaxia and this app installed (Python 3.11 or newer), and the browser tests' Node packages (Node 22,
pnpm through corepack):

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install "galaxia[dashboard] @ git+https://github.com/szeighami/Galaxia"   # or: pip install -e "../Galaxia[dashboard]"
pip install -e .
corepack pnpm install --frozen-lockfile
corepack pnpm exec playwright install chromium firefox webkit
```

Galaxia installed with `-e` from a checkout builds its dashboard's page when the dashboard first starts; build it once
before the browser tests: `python -m application_layer.server.page_build`. To try the app in a dashboard of your
own, add the folder holding this one to `AG_APPS_PATH` and restart the dashboard.

The panel (`panel/`) is DocWriter's own page, built against this app's backend and committed. To build it
again, from DocWriter's source (`src/upstream`, a git submodule, checked out by the build if it isn't) and pdf.js:

```sh
cd src && npm ci && npm run build
```

## Test

With the venv active (Galaxia's `application_layer/testing/README.md` says how each works):

```sh
python -m unittest discover -s tests                                               # its Python tests
python -m galaxia_app.conformance --app . -- python -m galaxia_docwriter.backend   # its backend against the protocol
python -m application_layer.testing.lint_panels                                    # its panel, linted
corepack pnpm e2e                                                                  # its browser tests: Chromium, Firefox, WebKit
```

`corepack pnpm e2e --project=firefox` runs one engine; `GALAXIA_E2E_PORT` sets the test dashboard's port.

## CI

`.github/workflows/tests.yml` runs all of these on each pull request and push to `main` (and by hand, against a
Galaxia branch if given). Galaxia's repository is private, so CI checks it out with a deploy key:

1. `ssh-keygen -t ed25519 -N "" -C galaxia-docwriter-ci -f galaxia_deploy_key`
2. In szeighami/Galaxia, Settings > Deploy keys: add `galaxia_deploy_key.pub`, read-only.
3. Here, Settings > Secrets and variables > Actions: a secret `GALAXIA_DEPLOY_KEY` holding `galaxia_deploy_key` (the
   private key). Then delete both files.

Galaxia depends on ag (szeighami/ag, private too), which pip fetches over SSH as Galaxia is installed, so CI
has a deploy key of it as well, the same way:

4. `ssh-keygen -t ed25519 -N "" -C galaxia-docwriter-ag-ci -f ag_deploy_key`
5. In szeighami/ag, Settings > Deploy keys: add `ag_deploy_key.pub`, read-only.
6. Here, Settings > Secrets and variables > Actions: a secret `AG_DEPLOY_KEY` holding `ag_deploy_key` (the private
   key). Then delete both files.

With either secret missing, a run says so in a notice and runs no tests.
