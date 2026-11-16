# Docky

A touchscreen dock for a second monitor on a Windows gaming PC: app tiles,
music and sound control, CPU/GPU temperatures — built so that using it never
pulls you out of the game on the main screen.

## What it does
- **App tiles, found automatically.** Docky reads the same list the Start
  menu uses, so every installed program (desktop, Store, Steam shortcuts)
  is available with its real icon, sorted into Games, Chat, Music, Browsers
  and Other. On first run it shows your installed games, chat and music apps
  and one browser.
- **Choose apps.** The collapsed "Choose apps" section at the bottom of the
  home screen expands into a searchable tick-list of everything installed.
  Web links are added under ⚙.
- **Back to game.** One big button, always at the top, hands keyboard and
  mouse back to the running game (or whatever fullscreen app you were in)
  after you have used Discord or a browser on Docky's screen.
- **Doesn't steal focus.** Docky's window never takes keyboard focus when
  touched. When you open something from it while a fullscreen game has
  focus, focus goes straight back to the game.
- **Opens things on Docky's screen.** A launched app's window is moved to
  the monitor Docky is on, beside Docky when there is room. Switch this off
  per tile (🖥) for games and launchers.
- **Sound that reflects reality.** Draggable master volume that shows the
  true level, mute, mic mute, and a per-app mixer (turn Discord down without
  touching the game).
- **Now playing** for any player — title, artist, cover art, play/pause/skip
  — via Windows' media-session API.
- **Game mode** when a known game is running: mic/sound mute, mixer, Xbox
  Game Bar screenshot/record.

## Install
Download `DockySetup.exe` (see [docs/WINDOWS_EXE.md](docs/WINDOWS_EXE.md)),
run it, done.

## Settings worth knowing
⚙ → "When I open something from Docky":
- **Keep focus on a fullscreen game** (default) — only protects focus when a
  fullscreen app or known game had it.
- **Always keep focus where it was** / **Let the opened app take focus**.

For best results run games in **borderless / windowed fullscreen**. In
exclusive fullscreen, Windows itself minimises the game the instant any
other window is activated; Docky restores it right away, but you will see a
flicker that borderless mode avoids entirely.

To add a game to game mode, add its process name to `GAME_PROCESSES` in
`app/server.py`.

## Code map
| File | Job |
|---|---|
| `app/server.py` | Flask + Socket.IO wiring, game detection, temps, entry point |
| `app/audio.py` | Core Audio: master/mic/per-app volume (pycaw) |
| `app/media.py` | Now playing + transport (Windows SMTC via winrt) |
| `app/apps.py` | Installed-app scan, icons, launching |
| `app/winfocus.py` | No-activate window, focus hand-back, moving windows to Docky's screen |
| `app/autostart.py` | Task Scheduler logon task |
| `app/config.py` | `%LOCALAPPDATA%\Docky\config.json` |
| `app/dashboard.html` | The whole UI |

## Develop
Fedora + Docker, no Windows needed for UI work: [docs/RIDER_GUIDE.md](docs/RIDER_GUIDE.md).

```bash
docker compose -f docker-compose.dev.yml up --build
```

```bash
DEV_MODE=true PYTHONPATH=app pytest -q
```
