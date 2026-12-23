<div align="center">

# 🐦 Pigeonhole

**A tiny self-hosted home for your scripts.**
Write Python and bash in the browser, run them with live output, and put them on a schedule, all from one small Docker container.

[![Publish image](https://github.com/josh-uk/pigeonhole/actions/workflows/publish.yml/badge.svg)](https://github.com/josh-uk/pigeonhole/actions/workflows/publish.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Docker](https://img.shields.io/badge/docker-ghcr.io-2496ED)

</div>

---

## Features

- **Browser editor** for Python and bash scripts, with syntax highlighting and `Ctrl/Cmd+S` to save, `Ctrl/Cmd+Enter` to run.
- **Live output.** Watch stdout and stderr stream in as the script runs, and stop it at any time.
- **Resizable panes.** Drag the dividers between the script list, the editor and the output (and on the History and Packages pages) to size them the way you like. Double-click a divider to reset it. Sizes are remembered in your browser.
- **Human-friendly scheduling.** Pick "Every 5 minutes", "Weekdays at 08:00" or "Monthly on day 1" from a builder, or drop to raw cron when you need to. The script list shows each schedule in plain English.
- **Run history.** Every run (manual, scheduled or package install) keeps its log, exit code and duration. **Clear all** on the History page deletes every finished run and its log; runs still going are kept.
- **Environment variables per script.** Give a script API keys, URLs and other settings from the editor (one `KEY=value` per line) instead of hard-coding them. They are passed to every run, manual or scheduled.
- **Global environment variables.** Set values every script needs (a shared API key, a base URL) once in Settings instead of copying them into each script. A script's own variable of the same name overrides the global one.
- **Webhook triggers.** Give a script a URL that anything able to send a POST can call to start it. Calls that arrive close together are batched into one run.
- **Chain scripts.** Optionally start another script when one finishes, on success, on failure or either way, so a cleanup can be followed by a report without timing two schedules.
- **Write scripts with an AI client.** A built-in MCP server lets Claude Code, Claude Desktop or another MCP client create, run and fix scripts here, using that client's own account.
- **Install what your scripts need.** Add Python packages with pip and system packages with apt (ffmpeg, jq, imagemagick and so on) from the UI. apt packages are remembered and put back if the container is recreated.
- **Full backup.** One button in Settings (or `GET /api/backup` from a backup tool) downloads a zip with everything needed to restore the server: scripts, schedules, webhooks, settings, environment variables, package lists and the files your scripts keep in the data directory. The database is copied with SQLite's backup API, so it is consistent even while scripts are running. Run logs are optional. See [Full backup and restore](#full-backup-and-restore).
- **Update check.** Settings shows the build you are running, whether a newer image has been published and what changed, with an optional ntfy message per new version. See [Updates](#updates).
- **Export your scripts.** One button in Settings downloads every script as a `.py` or `.sh` file in a zip, with a manifest of their schedules. Environment variables are left out.
- **Optional sign-in** through your own OpenID Connect provider (Pocket ID, Authentik, Keycloak and so on), limited to the groups you choose. Off by default. See [Signing in](#signing-in).
- **Failure alerts** to your [ntfy](https://ntfy.sh) topic when a script fails or times out.
- **Per-script timeouts** and an overlap guard, so a scheduled script never runs on top of itself.

> [!WARNING]
> Pigeonhole has **no login unless you [turn one on](#signing-in)**, and anyone who can open the UI can run code in the container. Scripts run as an unprivileged user, but that user may use `sudo apt-get` (this is how the Packages page installs system packages), so treat the container as trusted. Only expose it on a trusted network, turn on sign-in, or put it behind a reverse proxy that handles auth.

## Quick start

### Docker Compose

```yaml
services:
  pigeonhole:
    image: ghcr.io/josh-uk/pigeonhole:latest
    container_name: pigeonhole
    ports:
      - "8080:8080"
    environment:
      - TZ=Europe/London
      - PUID=1000   # run as this user id (see `id -u`)
      - PGID=1000   # and this group id (see `id -g`)
    volumes:
      - ./data:/data
    restart: unless-stopped
```

```bash
docker compose up -d
```

### Docker run

```bash
docker run -d --name pigeonhole -p 8080:8080 -e TZ=Europe/London -e PUID=$(id -u) -e PGID=$(id -g) -v "$PWD/data:/data" --restart unless-stopped ghcr.io/josh-uk/pigeonhole:latest
```

Then open **http://localhost:8080**.

### Build it yourself

```bash
git clone https://github.com/josh-uk/pigeonhole.git
cd pigeonhole
docker compose up -d --build
```

## Configuration

| Variable   | Default | Description                                                          |
|------------|---------|----------------------------------------------------------------------|
| `TZ`       | `UTC`   | Timezone used for cron schedules and timestamps.                     |
| `PUID`     | `1000`  | User id the app and your scripts run as. Files in `/data` are owned by it. |
| `PGID`     | `1000`  | Group id to match.                                                   |
| `MAX_RUNS` | `500`   | How many runs of history (and their logs) to keep.                   |
| `DATA_DIR` | `/data` | Where everything is stored. Mount this as a volume.                  |
| `UPDATE_REPO` | `josh-uk/pigeonhole` | GitHub repository (`owner/name`) checked for new versions. Point it at your fork, or set it empty to turn the check off. |
| `PUBLIC_URL`, `OIDC_*`, `PIGEONHOLE_API_TOKEN` | not set | Optional sign-in. See [Signing in](#signing-in). |

## Signing in

Pigeonhole has no login by default. To add one, use any OpenID Connect provider:

1. In your provider, create a client with the callback URL `https://pigeonhole.example.com/auth/callback` (your own address), and put the people who may use Pigeonhole in a group.
2. Set these on the container and recreate it:

| Variable | What it is |
|----------|------------|
| `PUBLIC_URL` | The address you open Pigeonhole at, such as `https://pigeonhole.example.com`. It must match exactly. |
| `OIDC_ISSUER` | Your provider's address, such as `https://id.example.com`. |
| `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | From the client you created. |
| `OIDC_ALLOWED_GROUPS` | Groups that may sign in, separated by commas. Being in any one of them is enough. |
| `PIGEONHOLE_API_TOKEN` | Optional. A long random value that lets other tools read the API without signing in (see below). |

All of them except the last are needed. If only some `OIDC_` variables are set, Pigeonhole refuses to start rather than run without a login. Remove them all to turn sign-in off.

- **Everyone who signs in can do everything**, including running code. There are no roles.
- **Sessions last 7 days.** Someone you remove from the group at your provider can't sign in again, but stays signed in until their session ends. To end every session at once, change the client secret.
- **Webhooks and MCP carry on as before.** They check their own tokens, so callers don't need to sign in.
- **Other tools that use the API need the token.** Set `PIGEONHOLE_API_TOKEN` and have them send the header `Authorization: Bearer <token>`. It only allows reading (`GET` under `/api/`), but that includes the full backup and every secret in it, so keep it as safe as a password.
- **If your provider is down**, run `docker exec pigeonhole pigeonhole login-link` for an address that signs you in once, within 5 minutes.
- **Scripts are trusted.** The client secret and API token are left out of their environment, but scripts run as the same user as the app, so this is not a barrier against a malicious script.

## How it works

| Thing | Where it lives |
|-------|----------------|
| Scripts, history, settings | SQLite database in `/data/pigeonhole.db` |
| Script files as they run | `/data/scripts/` |
| Run logs | `/data/runs/` |
| Python packages | A shared virtualenv in `/data/venv` (survives container recreation) |
| Python packages to reinstall after a restore | `/data/pip-requirements.txt` (only until it has been installed) |
| System packages | Installed with apt (via `sudo`) into the container; the list is stored in the database and re-installed on startup if missing |
| Working directory for scripts | `/data/work` |

- The container starts as root just long enough to map the `pigeonhole` user to `PUID`/`PGID` and fix ownership of `/data`, then drops to that user. The app and every script run unprivileged; only `apt-get` is allowed through `sudo`.
- Python scripts run with the virtualenv's interpreter, so anything you install on the **Packages** page is importable straight away.
- Scripts can find the data directory via the `PIGEONHOLE_DATA` environment variable.
- Environment variables, per script and global, are stored as plain text in the database (`/data/pigeonhole.db`) and are visible to anyone who can open the UI. Lines starting with `#` are ignored, and values can be wrapped in quotes.
- A run's environment is built in layers, each overriding the one before: the container's own variables, then the global variables from **Settings**, then the script's own. The editor lists the global names a script inherits and marks any it overrides.
- Schedules use standard 5-field cron. Weekly schedules are stored with day names (`mon,wed,fri`).

## Full backup and restore

**Settings → Full backup → Download backup** (or `GET /api/backup`) downloads `pigeonhole-backup-<date>.zip`, laid out like `/data` so it unpacks straight back into it:

| In the zip | What it holds |
|------------|---------------|
| `pigeonhole.db` | Scripts, schedules, webhook URLs, chaining, environment variables (per script and global), settings, the MCP token, the list of apt packages and run history (without the output, unless logs are included). Copied with SQLite's online backup API, so it is a consistent snapshot even if a run is writing to the database. |
| `pip-requirements.txt` | The Python packages in the virtualenv (`pip freeze`). |
| Everything else in `/data` | Files your scripts keep under `PIGEONHOLE_DATA` (state files, caches you wrote yourself and so on). |
| `runs/` | Run logs, only with **Include run logs** ticked (`GET /api/backup?logs=true`). |

Left out because they are rebuilt: the virtualenv (`venv/`), the scripts' working directory (`work/`), the copies of scripts written before each run (`scripts/`), `__pycache__` folders and symlinks. The zip is streamed as it is built, so a big data folder doesn't have to fit in memory.

To take backups from a backup tool, have it fetch the zip before each backup, for example in a pre-backup hook (with [sign-in](#signing-in) on, add `-H "Authorization: Bearer <PIGEONHOLE_API_TOKEN>"`):

```bash
curl -fsS -o /path/to/backups/pigeonhole-backup.zip http://192.168.1.10:8080/api/backup
```

> [!IMPORTANT]
> The zip contains secrets: environment variable values, webhook URLs, the ntfy URL and the MCP token. Store it somewhere private, such as an encrypted backup repository. Unless [sign-in](#signing-in) is on, the endpoint has no login, like the rest of Pigeonhole's API: anyone who can open the UI can download it, just as they can already read those values in the UI or run a script that reads `/data`.

### Restoring

1. Stop the container.
2. Move the old data folder out of the way, or start with an empty one. Don't unpack over a folder that still has the old database: a leftover `pigeonhole.db-journal` would be applied to the restored database.
3. Unzip the backup into the empty folder:

   ```bash
   unzip pigeonhole-backup-2026-10-31.zip -d ./data
   ```

   (`python3 -m zipfile -e pigeonhole-backup-2026-10-31.zip ./data` does the same where `unzip` isn't installed.)
4. Start the container. Pigeonhole creates a fresh virtualenv, installs the packages in `pip-requirements.txt` and the apt packages listed in the database (both show up on the History page) and deletes `pip-requirements.txt` once the install succeeds. File ownership is set to `PUID`/`PGID` on startup.

Schedules, webhook URLs and the MCP token carry on as before. A run that was still going when the backup was taken shows as failed.

There is deliberately no restore button: restoring replaces the database under the running app, its scheduler and any running scripts, and an upload endpoint would let anyone who can reach the UI replace everything in one request. With the container stopped there is nothing to race against.

## Exporting scripts

**Settings → Export scripts → Download all scripts (zip)** (or `GET /api/export`) gives you a zip with one file per script (`.py` or `.sh`, named after the script) and a `pigeonhole.json` manifest. The manifest lists each script's name, language, schedule, whether it is paused, timeout, the script that runs next and the webhook quiet period.

Environment variables (global and per script), webhook URLs, the MCP token and run history are **not** included, so the zip contains no secrets and is safe to keep in Git or a cloud folder. After a restore you set the variables again and press **Create webhook URL** for any script that had one.

## Notifications

Open **Settings**, paste your ntfy topic URL (for example `https://ntfy.sh/my-topic`) and press **Send test**. From then on a failed or timed-out script publishes a high-priority message.

## Webhooks

Open a script, expand **Webhook trigger** and press **Create webhook URL** (save a new script first). You get a URL like `http://<server>:8080/api/hooks/<token>`; a `POST` (or `PUT`) to it starts the script. A run started this way shows `webhook` as its trigger in History.

```bash
curl -X POST http://localhost:8080/api/hooks/<token>
```

Calls are batched rather than run one by one, which matters when something sends a burst of them (a batch of files being imported, for example):

- The script runs once the calls have been quiet for the **quiet period** (60 seconds by default, set it next to the URL and press Save; `0` runs straight away). A steady stream cannot hold a run back for more than ten times the quiet period.
- Calls that arrive **while the script is running** trigger one more run after it finishes, again after a quiet period.
- Waiting calls are kept in memory only, so a restart of the container forgets them. Keep a scheduled run as a safety net for anything that matters.

A body is optional. When the call has one, the script receives it in the `WEBHOOK_BODIES` environment variable, a JSON list with the body of every call the run was started for (in order, each cut to 1000 characters, at most 100). A call with no body adds nothing, and the variable is `[]` when no call had a body. It is only set for runs started by a webhook. This lets one webhook carry a choice, for example an action button in a notification that posts the name of the thing to act on:

```python
import json, os
for name in json.loads(os.environ.get("WEBHOOK_BODIES", "[]")):
    print("asked to handle", name)
```

Anything that can send a `POST` or `PUT` can call it: an app's webhook settings, a CI job, a cron entry on another machine, or `curl`. A request whose JSON body has `"eventType": "Test"` (the test button of many apps) is answered with a 200 without running the script. Use an address the sender can reach, such as the server's LAN IP and port.

> [!WARNING]
> The token in the URL is the only protection on a webhook, and anyone who has the URL can start the script. Treat it like a password: keep it on a trusted network, and press **New URL** if it leaks. **Remove** deletes it. The token is also visible to anyone who can open the UI, and appears in the container's request log.

## Chaining scripts

Open a script and expand **After this script**. Choose when (it succeeds, it fails or times out, or either way) and which script to run, then press **Save**. Chaining is off until you pick a script.

- The next script starts as soon as this one finishes, and shows `chain` as its trigger in History. It can have its own next script, so you can build a longer chain.
- A run you stop never starts the next script.
- If the next script is already running, it runs once more when that run finishes.
- Loops (a script that leads back to itself) are refused when you save. Deleting a script clears it from any script that ran it next.

## AI clients (MCP)

Pigeonhole has a built-in [MCP](https://modelcontextprotocol.io) server, so an AI client can write a script, save it here, run it, read the output and fix it until it works. The client does the thinking with its own account; Pigeonhole only provides the tools.

Open **Settings**, find **AI client (MCP)** and press **Turn on**. You get a server URL (`http://<server>:8080/mcp`) and a token. In Claude Code, copy the command shown there, which looks like:

```bash
claude mcp add --transport http --scope user pigeonhole http://<server>:8080/mcp --header "Authorization: Bearer <token>"
```

The section also has ready-made entries for GitHub Copilot CLI (a `copilot mcp add` command), Claude Desktop (an entry for `claude_desktop_config.json` that uses [mcp-remote](https://github.com/geelen/mcp-remote), so it needs Node.js) and Codex (a block for `~/.codex/config.toml`, shared by the Codex CLI, desktop app and IDE extension). They are built from the same URL and token.

Other clients: add a Streamable HTTP server with that URL and the header `Authorization: Bearer <token>`. Use an address the client can reach, such as the server's LAN IP and port.

The tools:

| Tool | What it does |
|------|--------------|
| `list_scripts`, `get_script` | Read scripts, their schedules, environment variable names and recent runs |
| `create_script`, `update_script` | Write or change a script, its schedule, timeout and the script to run after it |
| `set_env_vars` | Set or remove a script's environment variables. Values can be set but are never shown back, only the names |
| `set_global_env_vars` | Set or remove the global environment variables every script receives. Same rule: values are never shown back |
| `run_script`, `get_run`, `list_runs`, `stop_run` | Start a run and wait for its output, follow or stop it, list past runs |
| `list_packages`, `install_packages` | See and install pip and apt packages |
| `create_webhook`, `update_webhook` | Give a script a webhook URL (or replace it) and set its quiet period. The URL is never shown to the client; it can be saved into a script's environment variable instead |
| `delete_webhook` | Remove a script's webhook URL |
| `delete_script` | Delete a script |

The client is also told how scripts run here (working directory, `PIGEONHOLE_DATA`, environment variables for settings and secrets, exit codes for alerts), so what it writes fits from the start. Runs it starts show `mcp` as their trigger in History.

Switches in Settings limit what a client may change: creating and changing scripts (and their webhooks) and running them are on by default, installing packages and deleting scripts or webhooks are off. Reading is always allowed while MCP is on. Most clients also ask you to approve each tool call.

> [!WARNING]
> A client with the token can run code in the container, as a person using the UI can. Keep the token private, use MCP on a trusted network, and press **New token** if it leaks; **Turn off** disables MCP entirely. The token is visible to anyone who can open the UI.

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
DATA_DIR=./data uvicorn app.main:app --reload --port 8080
```

Run the tests with:

```bash
pip install -r requirements-dev.txt
pytest
```

The backend is a single FastAPI app in [`app/main.py`](app/main.py) (APScheduler for cron, asyncio subprocesses for runs, SSE for live logs). The UI is plain HTML and JavaScript in [`app/static/`](app/static), with CodeMirror loaded from a CDN, so there is no build step.

## Updates

**Settings → Version** shows which build you are running and whether a newer one has been published. Images record the commit they were built from, and Pigeonhole asks GitHub's public API (no token needed) for the newest commit whose image finished publishing, so it only offers an update once that image can be pulled. When you are behind, it lists the changes since your build and gives the `sha-` tag to update to. A dot on **Settings** flags an available update.

The check runs at most once an hour (**Check now** forces one). Tick **Tell my ntfy topic when an update is available** to get one message per new version. Pigeonhole doesn't update itself: change the image tag (or pull `latest`) and recreate the container. Builds made from source without the `PIGEONHOLE_VERSION` build argument show as a development build and skip the check.

## Image tags

Every merge to `master` publishes to GitHub Container Registry:

- `ghcr.io/josh-uk/pigeonhole:latest`
- `ghcr.io/josh-uk/pigeonhole:sha-<short-commit>` for pinning to an exact build

Only the 10 newest builds are kept: after each publish, older `sha-` tags and their images are deleted. A container already running an old tag keeps working, but that tag can no longer be pulled, so pin to a recent one.
