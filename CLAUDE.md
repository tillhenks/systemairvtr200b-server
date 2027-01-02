# CLAUDE.md

Reads and writes registers of a Systemair VTR 200/B ventilation unit over Modbus and serves them over HTTP.
See README.md for setup and the API; this file only holds the rules that are not obvious from the code.

## Target platform
The project runs on a **Raspberry Pi 3 Model B** (1 GB RAM, SD card) with DietPi, Docker Compose and systemd.
When a choice has to be made (images, packages, logging, limits), pick what works best there:
- Images and packages must exist for 64-bit and 32-bit ARM, without compiling on the Pi.
- Keep RAM and CPU use modest, and write as little as possible to the SD card.
- Note any Pi or DietPi assumption you could not verify.

## Compatibility
Other clients use the HTTP API, among them a Homey app that can't be updated at the same time.
- Keep all existing addresses, fields and answers working. Adding fields or endpoints is fine.
- Clients find registers by part of their **name** and use the scaled `value`. `tests/test_clients.py` holds what
  they rely on. Never change that file to make a change pass; ask the owner first.
- `GET /write/<address>?value=<n>` must keep working and answer "queued" at once.
- `API_TOKEN` is optional and only for writes. Reading never needs it.
- Anything that could still affect a client is listed for the owner before pushing, and described in the README.

## Modbus
- Register addresses in the code are **one lower than in the Systemair manual** (D24810). They are correct and
  tested on the real unit, don't "fix" them.
- Registers are read in batches, also over small gaps. Keep it that way, one request per register is many times slower.
- All registers that the server or `tools/read_registers.py` uses are listed in `registers.py`, and only there.
  Those marked `server=False` are only for the tool. Removing the mark adds a register to the API.
- A register can only be written if it has `write` limits there. Take the limits from the manual. If it gives
  none, say so in the comment there and tell the owner.
- This controls a real unit in a home. Never send writes to it to test something, unless the owner asks for it.

## Git
- Commit locally when asked. **Always ask the owner before pushing; never push without asking first.** Never push
  to `main`.
- Review a change before committing it.
- A normal fix or suggestion must go through a review by a separate agent (not the one that wrote it) before
  it can be pushed. Resolve its findings, or report them to the owner when asking to push.
  Really small text changes (e.g. a typo or a wording tweak in docs) do not need this review.
- Make small commits, each one a step that works and can be backed out by itself, with its tests in the same commit.
  On a branch that isn't merged yet, fold a fix into the commit it belongs to instead of adding a new one.
- The owner reviews and is responsible for every commit, so the owner is both author and committer, never Claude.
  Before the first commit in a session, set `user.name` and `user.email` for this repository only (`git config`,
  not `--global`) to the committer of the latest commit that has the owner's `@users.noreply.github.com` address.
  Never use another email address of the owner. If no such commit exists (in a shallow clone, fetch more history
  first), ask. When amending a commit that has another author, use `--reset-author`. Don't sign commits with a key
  that isn't the owner's.
- Commit messages:
  - Start with a short but descriptive heading row that completes the sentence "After applying, this change
    will ...", e.g. `Keep reading when one register fails`. Then a blank line and the body.
  - Wrap the body at 72 characters at most, with real line breaks (never a literal `\n`).
  - Describe what the change does, not how it is done, in good, plain English. Include examples if relevant.
  - Keep it fairly short, but descriptive enough for a human to understand what it involves, solves or changes.
  - No `Co-Authored-By` or other attribution lines in commit messages.

## Secrets and privacy
- **This repository is public.** Reusing code or text from the owner's private repositories is fine, but never
  private information, wherever it comes from. That includes, but is not limited to: keys, tokens and passwords,
  Homey IDs, device and log IDs, remote access or webhook addresses, real network addresses, serial numbers,
  email and home addresses, and anything that shows who lives in the home or when they are there.
- Check every change for this before committing. Use made-up values in examples and tests. If unsure whether
  something is private, ask the owner.
- **Never open, read, cat, grep or print `.env`** (nor any other real `*.env`), not even partly. Moving it or
  checking that it is git-ignored is fine. Read `.env.example` instead. The same goes for git: never run `git log -p`,
  `git show`, `git diff` or similar in a way that could output such a file. Use `--stat` / `--name-only`, or limit the
  command to other paths, e.g. `git log -p -- . ':!*.env'`.
- Never put real values in code, docs, tests, commits or logs: the API token, the adapter's serial number, network
  addresses. Only `.env.example` is committed, without real values.
- Never commit real readings. They show when people are at home.

## Container constraints (keep when changing compose or the Dockerfile)
- Non-root user, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, and small `pids_limit` and `mem_limit`.
  Only the `/tmp` tmpfs is writable (`ipc: none` removes `/dev/shm`). The serial adapter is the only device; never
  use `privileged`. The container can't open connections to the internet.
- `.dockerignore` lets in only the files it lists. A new file the app needs must be added there and in the Dockerfile.
- Python packages are pinned to exact versions, including indirect ones, and the base image by digest.
- systemd restarts the container, so compose has `restart: "no"`. Building is a separate step, never done at boot.
- New settings go in `docker-compose.yml`, `.env.example` and the table in the README.

## Web page
- It loads nothing from the internet, and shows text from the server as text, never as HTML.
- Scripts and styles go in `static/`. The browser is told not to run any that are inside the HTML.
- It must work on a phone, in light and dark mode, and use real units (21.5 °C, not 215).

## Logging and health
- Logs go to stdout and end up in `journalctl`; no log files or log volume, and Docker keeps no copy.
  Keep logging low-volume, details belong in `log.debug`. Never log the token.
- The container health check uses `/ready`. `/health` always answers 200, because clients may use it.

## Checking changes
There is no ventilation unit or adapter outside the Pi. After a change run `.venv/bin/python -B -m pytest` (setup in the
README), and add a test for every fault that is fixed. Tests use made-up data and need no hardware.
To exercise the whole app, let a small scratch script play the unit on a pseudo terminal (`pty`) and point `SERIAL_PORT`
at it. Say clearly what was only tested that way and not on the real unit.
For changes to the Dockerfile or compose, also build the image and start it with the limits above.
