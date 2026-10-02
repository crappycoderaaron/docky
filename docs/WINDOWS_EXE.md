# Deployment: download, install, done

No pip, no Docker Desktop, no separate hardware-monitoring app, no
typing `localhost` into a browser. One installer, one app icon.

## One-time setup (you, as the developer)
1. Get the bundled hardware library once: `native/GET_DLL.md` → drop
   `LibreHardwareMonitorLib.dll` into `native/`, commit it.
2. Push to GitHub. Every push to `main` triggers a free `windows-latest`
   GitHub Actions run that builds `DashboardSetup.exe`.
3. Actions tab → latest "Build Windows EXE" run → download the
   `DashboardSetup` artifact.

## For you or a colleague, on the gaming PC
1. Run `DashboardSetup.exe` → Next → Next → (optionally tick "start
   with Windows") → Finish.
2. Launch **Aaron's Dashboard** from the Start Menu. Windows will show
   **one UAC prompt** the first time (and every launch) — this is
   unavoidable for any app reading per-core CPU/GPU sensors, not
   something specific to this app or a sign something's wrong.
3. A window opens showing the dashboard directly — no browser, no URL,
   nothing else to open or configure.

That's the entire experience: download → install → run → boom.

## What's actually bundled vs. what still can't be
- **Bundled, not separately installed:** the Flask server, the UI, media
  key control, game detection, and hardware sensor reading (via the
  linked `LibreHardwareMonitorLib.dll`) — all inside one exe + one
  small DLL the installer places next to it.
- **Cannot be removed, by Windows' own design:**
  - The UAC prompt on launch (hardware sensor access requirement).
  - "Show now playing" / "mini player" only work if Apple Music itself
    has focus — there's no global media key for those two, only for
    play/pause/next/prev/volume.

## Where Docker still fits
Only your own dev loop on Fedora (`docker-compose.dev.yml`,
`DEV_MODE=true`) — it never ships to the Windows PC.
