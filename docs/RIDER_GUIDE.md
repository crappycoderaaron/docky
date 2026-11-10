# Rider + Docker guide

Goal: never run `pip install` on Fedora, not even in a local venv.
Rider talks to Python running *inside* the container.

## 1. Prerequisites
- Docker running on Fedora (`systemctl status docker` or Docker
  Desktop, whichever you use).
- Rider with the **Python** plugin enabled (Settings → Plugins →
  search "Python" → enable, if not already).

## 2. Open the project
`File → Open` → the `dashboard/` folder (the one containing `app/`,
`docker-compose.dev.yml`, etc.).

## 3. Point Rider's Python interpreter at the container
This is the key step — it replaces a local venv entirely.

`File → Settings → Project: dashboard → Python Interpreter → Add Interpreter → On Docker Compose`
- **Configuration file(s):** `docker-compose.dev.yml`
- **Service:** `dashboard`
- **Python interpreter path:** leave default (`python3`)
- Click **Next** — Rider builds the image (via `Dockerfile.dev`,
  which installs `requirements-dev.txt`) once, and creates a remote
  interpreter backed by that container.

From here on, Rider's autocomplete, "Install requirement" quick-fixes,
and the built-in package manager UI all operate *inside* the
container — nothing touches Fedora's system Python or any local venv.

## 4. Add a Run/Debug configuration
`Run → Edit Configurations → + → Python`
- **Interpreter:** select the Docker Compose interpreter from step 3
  (not a local one)
- **Script path:** `app/server.py`
- **Environment variables:** `DEV_MODE=true`
- **Working directory:** project root

Click **Run** or **Debug** — Rider starts the `dashboard` service via
docker-compose, and Debug mode lets you set breakpoints in
`app/server.py` and `dashboard.html`'s socket events normally; Rider
handles attaching its debugger inside the container automatically, no
manual `debugpy` setup needed.

Open `http://localhost:5000` on Fedora to see it (the compose file
already maps port 5000 out of the container).

## 5. Adding a new Python package later
1. Add it to `requirements-dev.txt` (dev-only deps) or `requirements.txt`
   (if it's also needed in the Windows build).
2. Rider will flag the unresolved import; use the quick-fix, or just
   rebuild: `Services` tool window → right-click the `dashboard`
   service → **Rebuild**. Either way, the package installs inside the
   container image, never locally.

## 6. Connect your GitHub account
`Settings → Version Control → GitHub → +` → sign in via browser OAuth
or a personal access token.

## 7. Push
- Commit tool window (`Cmd/Ctrl+K`) → stage everything (`.gitignore`
  already excludes build artifacts, `.idea/`, etc.) → write a message →
  **Commit and Push**.
- First push, no remote yet: Rider's push dialog offers **"Share
  Project on GitHub"** — pick public/private, it creates the repo and
  pushes in one step using the account from step 6.

## 8. What happens after pushing
Two GitHub Actions workflows fire automatically (both free):
- `ci.yml` — lints and tests using `requirements-dev.txt` on a Linux
  runner, mirroring exactly what your container just ran.
- `build-windows-exe.yml` — builds the real `DockySetup.exe` on a
  Windows runner (pushes to `master`, tags, or run by hand) using the *full* `requirements.txt` (this is the only
  place the Windows-only packages (`pywebview`, `pythonnet`, `pycaw`,
  `winrt-*`) actually get installed — they can't
  run in the Linux dev container at all, which is why they're split out).

Track both under Rider's **GitHub** tool window tab, or the repo's
Actions tab in the browser.

## Recap: two separate dependency worlds, on purpose
| | Where it runs | Deps file | Installed by |
|---|---|---|---|
| Dev loop | Docker container on Fedora | `requirements-dev.txt` | Rider, via Docker Compose interpreter |
| Real app | Windows PC | `requirements.txt` | GitHub Actions Windows runner, baked into `DockySetup.exe` |

You never manually install either — Docker owns the first, CI owns
the second.
