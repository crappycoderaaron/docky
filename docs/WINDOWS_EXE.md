# Deployment: download, install, done

No pip, no Docker Desktop, no separate hardware-monitoring app, no
typing `localhost` into a browser. One installer, one app icon.

## Getting an installer
- **Every push to `master`** runs the "Build Windows installer" workflow on a
  free `windows-latest` runner. Actions tab → latest run → download the
  `DockySetup` artifact.
- **A release:** push a tag like `v2.0.0` and the same workflow attaches
  `DockySetup.exe` to a GitHub Release with generated notes.
- **Any branch, by hand:** Actions → Build Windows installer → Run workflow.

The build refuses to produce an installer unless the packaged `docky.exe`
passes its own `--selftest` on the runner (audio API, media-session API,
installed-app scan and icon extraction, window/monitor calls, WebView stack),
so a missing bundled module fails the build instead of the user.

## On the gaming PC
1. Run `DockySetup.exe`. One UAC prompt. Leave **"Start Docky when I sign in"**
   ticked unless you'd rather start it by hand.
2. Docky opens on your second screen (first run) and remembers where you
   move it afterwards.
3. Tap ⚙ to tick the installed apps you want as tiles.

Upgrading: just run the newer `DockySetup.exe` over the old one. An old
"Aaron's Dashboard" (v1) install is removed automatically.

## What the installer does
| | |
|---|---|
| Toolchain | Inno Setup (6.6+/7), modern wizard, follows Windows light/dark mode |
| Install location | `C:\Program Files\Docky` (64-bit) |
| App layout | PyInstaller one-folder build: `docky.exe` + `_internal\` (starts faster than the old single-file exe, which unpacked itself on every launch) |
| Start with Windows | Task Scheduler logon task "Docky", run with highest privileges — **no UAC prompt at login** |
| WebView2 | Checked; downloaded from Microsoft only if missing (Windows 11 always has it) |
| Uninstall | Stops Docky, removes the task and files. Settings in `%LOCALAPPDATA%\Docky` are left alone |

## Where things live at runtime
- `%LOCALAPPDATA%\Docky\config.json` — chosen tiles, links, options, window position.
- `%LOCALAPPDATA%\Docky\icons\` — cached app icons (delete to regenerate).
- `%LOCALAPPDATA%\Docky\docky.log` — look here first when something misbehaves.

## What still can't be removed, by Windows' own design
- **Admin rights.** Reading CPU/GPU sensors requires elevation. Starting Docky
  from the Start menu shows a UAC prompt; the sign-in task does not.
- **SmartScreen warning on first run of the installer.** The installer is not
  code-signed (a certificate costs money). "More info" → "Run anyway".

## Where Docker still fits
Only your own dev loop on Fedora (`docker-compose.dev.yml`,
`DEV_MODE=true`) — it never ships to the Windows PC. In dev mode audio,
music, the app list and launching are all faked so the UI can be exercised
in a browser at `http://localhost:5000`.
