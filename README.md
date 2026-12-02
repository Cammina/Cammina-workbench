# Cammina workbench server

The server behind the Cammina Evidence Workbench. It is the piece described in the
[platform roadmap](https://github.com/VanessaP71/Cammina-Vault/blob/master/_docs/cammina-platform-roadmap.md),
items P-04 and P-05.

The workbench used to run in a browser and talk to GitHub and Claude directly, with keys
kept in the browser. This server sits in between:

- **Sign-in on every request.** Cloudflare Access's signed token is checked by the server
  itself, not trusted on sight.
- **Keys stay on the server.** The GitHub key and the Amazon Bedrock credentials never reach a
  browser, and never appear in a reply or a log.
- **One commit per save**, under the signed-in person's name. If someone else changed a file
  after it was opened, the save is refused and nothing is written.
- **Only the vault's own folders.** Scripts, tools, settings and `.github` can only change
  through GitHub, by a person. Nothing can be deleted through the workbench.
- **The vault's checks run first**: the quote check (`_scripts/verify_quotes.py`, ported),
  the evidence note checks, valid JSON, no template residue. A save is blocked by problems it
  adds, not by old problems already in a file.
- **Claude through Amazon Bedrock in London**, approved models only, a daily limit per person.
- **A record** of every save and every Claude call: who, when, which files or model, how many
  tokens. Never the text.
- **Requests that change anything must come from the workbench page itself**, so another
  website cannot use someone's sign-in.

## Run the tests

```
python -m venv .venv
.venv\Scripts\python -m pip install -e .[test]
.venv\Scripts\python -m pytest
```

To also compare the quote check with the vault's own script across the real vault, set
`CAMMINA_VAULT` to a local clone first.

## Run it on one computer

Copy `.env.example` to `.env`, set `WORKBENCH_AUTH=local`, `WORKBENCH_LOCAL_USER`, a
`GITHUB_TOKEN`, and **a test branch** in `WORKBENCH_GITHUB_BRANCH`, never `master` while
developing. Then:

```
.venv\Scripts\python -m uvicorn workbench_server.app:app --host 127.0.0.1 --port 8765 --env-file .env
```

Local mode only answers requests from the same computer.

## How the workbench page uses it

The server serves the workbench page straight from the vault (`_tools/cammina-workbench.html` on
its branch), so there is still one copy of the workbench and the server always shows the current
build. Before the page's own code runs, the server loads `workbench_server/static/bridge.js`. The
bridge answers the page's GitHub and Claude calls through the server, so the workbench file does
not change and keeps working on its own, as before, until everyone has moved to the site.

## Try it end to end without touching GitHub

```
.venv\Scripts\python dev\fake_vault_server.py C:/Users/nessp/Cammina-Vault 8790
```

This loads a copy of the local vault into a pretend GitHub, runs the server against it with a
canned Claude reply, and serves the workbench at http://127.0.0.1:8790/. Saves land in the
pretend copy and are thrown away when it stops.

## Where the code came from

`access.py`, `github.py`, the evidence note checks and the test fakes are adapted from Peter
Clarke's Vault Store (`peteclarkez/camminia-model`, `V2/01-Vault-Store`). `quotecheck.py` is a
port of the vault's `_scripts/verify_quotes.py`; `tests/test_quotecheck_parity.py` keeps the
two in step.

## Not done yet

- A test against the real GitHub on a vault test branch, which needs a GitHub key for the server.
- Bedrock model ids are not set; they are filled in when the Amazon account is set up (stage 3).
- Deployment beside the Vault Store on the server (stage 4), after the handover from Peter.
- Checking copy checker uploads for personal data (roadmap K-02) and keeping reviewed results
  with their permission (K-05).
