# Chess Screen Coach

Real-time chess analysis drawn **on top of any chess site or app**. It only
looks at the screen — no browser extension, no account, no API. Calibrate once,
then arrows show the engine's best move and every move you play is graded
(**Brilliant / Great / Best / Good / Inaccuracy / Mistake / Blunder**).

Works with chess.com, lichess, desktop apps, puzzles, analysis boards — anything
that puts a board on screen.

## Quick start

**No Python needed:** double-click `dist\ChessScreenCoach.exe` — one self-contained
file with Stockfish inside.

Or from source:

```bat
run.bat
```

or `python main.py`.

1. A dim overlay appears: **drag a box around the chess board while it shows the
   starting position**, then pick which colour is at the bottom. A small border,
   coordinate strip or loose margin is trimmed automatically, even on a busy page.
2. Templates for every piece are learned from *your* board theme and saved in
   `calibration/`. The panel shows the recognised position — check it once.

**Already know the theme? Use a preset.** The calibration dialog also offers
ready-made presets for common sites and piece sets (chess.com, lichess,
chessnut; both orientations). With a preset nothing is learned from the screen,
so the board may show **any position** — drag the box and the current game is
read straight away (you are only asked whose turn it is when the position does
not make that obvious). A preset is picked by name, and any calibration you
already have can be stored with **“Save current calibration as a preset…”** so
it can be reused on another site or board theme without calibrating again.

3. Play. On your turn a coloured arrow points at the best move; when you move,
   a badge grades it.
4. The panel is a dark dashboard: status, the last-move grade, engine lines and
   a mini-board of what the coach currently sees. Hide or show that mini-board
   with the **Board** button in the header (or the ♟ icon in the left rail).

If the board already shows a game in progress, use **Sync from screen** and pick
whose turn it is. Sync reads several settled frames and only accepts a position
that most of them agree on, so a piece that is still animating, the mouse
cursor or a leaked arrow doesn't corrupt it. A position is only accepted when
all 64 squares are readable — if every frame has a covered square it says so
instead of silently dropping a piece. If the coach ever loses the thread
mid-game, it re-reads the position **automatically** (no button) and continues.

**Playing Black?** You do not need to do anything special: calibrate with the
board as it is (black at the bottom if the site flips it), answer **Black** to
the orientation question, and the coach reads it correctly. If the site flips
the board *during* a game (or you switch sides), the flip is detected
automatically and **Auto** follows the side at the bottom, so White's single
pawn move is picked up for you. If a site keeps White at the bottom even when
you play Black, set **Side = I play Black** in the panel.

## Building the .exe

```bat
build.bat
```

That produces `dist\ChessScreenCoach.exe` (~180 MB; Stockfish and Qt included).
Requires `pip install pyinstaller pillow` (already available here).

- First launch takes a few seconds while the one-file bundle unpacks.
- The exe is unsigned, so Windows SmartScreen may ask: **More info → Run anyway**.
- Calibration lives in a `calibration` folder **next to the exe**; moving the exe
  starts from scratch.
- `build.bat -Onedir` builds a folder instead (faster startup); `build.ps1` can be
  run directly too.
- The control panel automatically moves itself off the board after calibration so
  it never appears in the area being read.

## What you see

| Where | What |
|---|---|
| Arrow on board | Engine's top move for the side to move (green best, blue `!` great, cyan `!!` brilliant) |
| Arrow tag | `!!` / `!` / `Best` on the destination square |
| Badge under board | Grade of the move just played, e.g. `??? Bad Blunder · -3.20 · loses ~3.2 pawns` |
| Panel table | Top 4 engine lines with eval (White's view) and rating, under a thin advantage gauge |
| Position card | What the tool currently thinks is on the board — the fastest way to spot a misread. Toggle it with **Board** in the header: off = compact panel, on = expanded panel with the board |
| Hotkeys | `Ctrl+Alt+O` arrows on/off · `Ctrl+Alt+B` panel on/off · `Ctrl+Alt+P` pause |

Panel options: **Side** (Auto = you at the bottom / force White / Black / Both
sides), **Arrows** (best only or best + top 3), **Think time** (0.1–5 s per
move). Higher think time = stronger arrows, slower updates.

## How the move ratings work

Ratings are a heuristic, not chess.com's proprietary algorithm:

- **Brilliant `!!`** — best move, a real material sacrifice, still holding the
  evaluation, and not already winning by 3+ pawns.
- **Great `!`** — best move and at least 0.5 pawns better than the second-best
  move (the only move that keeps the position).
- **Best / Excellent / Good** — 0 / ≤0.10 / ≤0.50 pawns worse than best.
- **Inaccuracy `?` / Mistake `??` / Blunder `??? Bad`** — more than 0.50 / 1.00 /
  3.00 pawns worse than best.

## Requirements

- Windows 10/11, Python 3.10+ with `PySide6`, `opencv-python`, `numpy`, `mss`,
  `python-chess` (already installed on this machine).
- Stockfish `engine/stockfish.exe` (bundled). Re-download with
  `powershell -ExecutionPolicy Bypass -File download_engine.ps1`.
- The whole board visible, not covered by other windows, and no board-flip
  animation while the tool reads it.

## Tips

- Calibrate with the board zoomed to a comfortable size (≥ 480 px wide) and the
  starting position. Draw the box around the board; borders, coordinate strips
  and page margins are found and trimmed automatically. Keep the whole board
  inside the box, on one monitor, and make sure no window covers it.
- If ratings stop updating: press **Sync from screen**. Sync waits for the board
  to stop animating and agrees on the position across several frames, so it either
  reads the real position or tells you what is wrong (black capture, board
  off-screen, board still moving, unreadable squares). If pieces still look
  wrong, recalibrate (piece theme/size changed, or the board moved).
- The overlay is hidden from screenshots/recordings (`WDA_EXCLUDEFROMCAPTURE`),
  so it won't show up in captures — and more importantly, it can't pollute the
  tool's own screen reading. On older Windows builds it briefly blinks instead.
- Troubleshooting is explicit: a shifted/off-screen box, a locked or black
  screen, or a board that never stops changing produces a message instead of a
  guessed position.
- Puzzles and analysis boards work too — set **Side = Both sides**. Sync detects
  a board that is flipped on screen and updates the saved calibration.
- A position is read from settled frames, so move counters (50-move rule) and
  threefold-repetition history aren't known. Castling rights are inferred from
  king/rook placement. None of this changes the engine's best-move advice.

## Development

```
python -m pytest tests -q     # 162 headless tests: ratings, tracking, recognition, capture, sync/resolver, GUI, worker thread, updater
python main.py --demo         # print Stockfish's top lines, no GUI
```

Layout: `chess_overlay/engine.py` (Stockfish + ratings), `tracker.py`
(pixels → legal moves), `recognizer.py` (templates + classification),
`capture.py` (region checks, blank detection, frame settling), `reader.py`
(multi-frame consensus + orientation), `worker.py` (background pipeline),
`overlay.py` (arrows, calibration), `panel.py` (UI), `icons.py` (SVG icons),
`updater.py` (update manifest + in-app modal), `main.py` (wiring,
settings, hotkeys). Packaging lives in `build.ps1` / `build.bat`; the icon
generator and SVG icons live in `assets/` (bundled into the exe). See `SPEC.md`.

### Updates

At startup the app checks the manifest published on `main`:

`https://raw.githubusercontent.com/wafina827/Lolokches/main/manifest.json`

Set `CSC_UPDATE_URL` to point at another manifest (for example a local test
server). If the manifest cannot be fetched, the check fails silently.

```json
{
  "version": "1.0.1",
  "notes": "New light UI, fixed Reset button, and in-app update checks.",
  "url": "https://github.com/wafina827/Lolokches/releases/download/v1.0.1/ChessScreenCoach.exe",
  "sha256": "<sha256 of the release exe>",
  "whats_new": "https://github.com/wafina827/Lolokches/releases/tag/v1.0.1"
}
```

Relative `url` / `whats_new` values resolve against the manifest URL. When the
manifest version is newer than `CURRENT_VERSION`, the panel shows the update
card: **Later** / ✕ close it, **Update now** downloads with a progress bar
then hands the file to the OS (status changes `Downloading...` →
`Installing...`). Missing URL, failed download, checksum mismatch or a failed
launch leave the card open with a red `Update failed: …` message and a
**Retry** button — it never reports a success it did not observe.

Publishing a release (example `1.0.2`):

1. Bump `CURRENT_VERSION` in `main.py`, commit and push.
2. Run `powershell -ExecutionPolicy Bypass -File build.ps1` to build
   `dist\ChessScreenCoach.exe`.
3. Create a GitHub release tagged `v1.0.2` and upload the exe as asset
   `ChessScreenCoach.exe`.
4. Update `manifest.json` (`version`, `notes`, release asset `url`, `sha256`
   from `Get-FileHash dist\ChessScreenCoach.exe -Algorithm SHA256`, and
   `whats_new`), commit and push. Apps on older versions now offer the update;
   apps already on `1.0.2` see the same version and stay quiet.
   `tests/test_updater.py` checks that the committed manifest is valid and
   matches `CURRENT_VERSION`.

## Fair play

This is a study/training and post-game review tool. Using engine assistance in
rated online games breaks those sites' rules and can get your account banned.
Use it for unrated games, puzzles, analysis boards, or reviewing your own play.
