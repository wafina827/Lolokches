# Spec: Screen-Cheat — Real-Time Chess Overlay — V1

## Assumptions (correct me anytime, these default in V1)
1. **Windows desktop**, Python 3.14. Works on *any* chess site/app (chess.com,
   lichess, desktop apps, analysis boards) because it only reads pixels from
   the screen — no browser extension, no DOM/network hook, nothing injected.
2. The board is visible, axis-aligned and square on screen (no 3D/perspective).
3. You calibrate once per board/theme by dragging a box around the board while
   it shows the **starting position** — the app learns your piece images from
   that, so it works with any piece theme. (Auto-detect is attempted too.)
4. Your colour is White-at-bottom or Black-at-bottom (you pick at calibration;
   "Analysis" mode = always suggest for the side to move).
5. "Only on screen": arrows are a transparent, click-through overlay window on
   top of everything. Optional Windows *exclude-from-capture* flag hides the
   overlay from screenshots/recording while you still see it.

## Objective
Real-time coach: watch the board, maintain the game internally, run Stockfish,
draw coloured arrows for the next move and label move quality live.

- Best move → thick green arrow + panel list (MultiPV top 4 with evals).
- Brilliant (!! cyan/purple) / Great (! blue): heuristic labels (below).
- Bad: when *you* play a move, flash its verdict (!!, !, Best, Good,
  Inaccuracy, Mistake, Blunder) with centipawn loss. Blunders are red.
- Works anywhere chess is on screen; nothing touches the site/app.

## Tech Stack
Python 3.14 · PySide6 (panel + overlay) · python-chess + Stockfish (bundled
`engine/stockfish.exe`, sf_19) · OpenCV + mss (screen capture + recognition) ·
numpy. All already available except the bundled engine binary.

## Commands
```
run.bat                  # launch (uses stockfish.exe + calibration)
python main.py           # same, if Python is on PATH
python -m pytest tests -q  # headless logic tests (no GUI/display needed)
python main.py --demo    # analyse the start position with no screen capture
```

## Project Structure
```
main.py                  entry: panel, calibration flow, main loop wiring
chess_overlay/
  engine.py              Stockfish wrapper: MultiPV analysis, move classification
  recognizer.py          template learning, square classification, capture rectangle
  capture.py             region validation, blank detection, frame settling
  reader.py              multi-frame consensus + orientation choice for Sync/startup
  screens.py             Qt-logical <-> physical-pixel mapping across DPI/monitors
  presets.py             reusable calibrations: bundled themes + user-saved presets
  tracker.py             diff recognised board vs legal moves -> game state
  overlay.py             transparent click-through arrow window (+ calibration drag)
  panel.py               dashboard panel: status, mini-board (toggleable), top moves, verdict, settings
tests/                   engine classification, tracker inference, capture settling, synthetic recognition, GUI flows
engine/stockfish.exe     bundled Stockfish
```

## How it works (pipeline)
1. **Calibrate**: drag box around board, pick orientation/colour. The capture is
   taken from a settled screen (not mid-animation), and every piece template is
   learned from those exact squares. Alternatively choose a **preset**: bundled
   themes for chess.com/lichess/chessnut (both orientations) or any calibration
   saved as a user preset. Presets skip learning, so the box may show any
   position; the side to move is derived from the position (asked only when it
   cannot be inferred). Presets live in `presets/` next to the exe, so they
   survive updates and can override a bundled preset by name.
2. **Watch**: poll the board region (~4.5×/s). A shifted/off-screen box, black
   capture (locked screen, covered board) or unstable frames are reported, never
   guessed. When the image is stable for 2 frames, classify all 64 squares
   (background-subtracted template match).
3. **Track**: find the legal move in the internal `chess.Board` that transforms
   the old board into the recognised one (handles castling, en-passant,
   promotion). This infers side-to-move/move history from pixels alone. If no
   legal move explains a stable frame twice in a row, the app re-reads the board
   automatically (multi-frame consensus) and restarts tracking from it — this is
   why an opponent's single move comes through even after a missed frame.
4. **Analyse**: on my turn, Stockfish MultiPV=4 (`--time` per move, default 0.4s).
5. **Draw**: overlay arrow(s) scaled from-square → to-square (elbow path for
   knights), coloured/labelled; panel shows verdict for the move just played.
6. **Sync / startup**: capture a run of settled frames, read each in both
   orientations, and accept only the position a majority of frames agree on.
   A single frame with an overlay arrow, a dragging piece or a moving window is
   outvoted; an unsettled board, an off-screen box or a position with any
   unreadable square raises a clear message instead of a wrong FEN. A screen
   position reachable from the tracked board in 1–2 plies is replayed without
   asking whose turn it is; an ambiguous jump asks (manual Sync) or refuses to
   guess (automatic re-sync). Calibration locates the 8x8 grid inside a loosely
   drawn box using a shared square period, bottleneck edge score and
   checkerboard validation, trimming borders/coordinate strips/page margins;
   bottom-colour detection corrects a mis-clicked orientation.

### Move-quality heuristics (documented, testable)
Let `loss = bestScore - playedScore` (cp, mate scores bounded), gap = 2nd-best cp loss.
- **Brilliant (!!)**: best move AND a real material sacrifice (gives ≥200cp
  more than it takes and can be recaptured) that holds the evaluation within
  50cp of best, and the position is not already winning by ≥300cp.
- **Great (!)**: best move AND gap to 2nd-best ≥ 50cp (only move that doesn't
  drop the evaluation).
- **Best**: played = PV1. **Excellent/Good**: loss ≤ 10 / ≤ 50.
  **Inaccuracy**: loss ≤ 100. **Mistake**: loss ≤ 300. **Blunder (bad)**: loss > 300.

## Testing Strategy
Headless pytest: classification thresholds on fixed analyses; tracker inference
incl. castling/en-passant/promotion; recognizer on synthetic rendered boards
(shapes on two bg colours) incl. flipped orientation; `fit_board_rect` on busy
pages, loose/asymmetric boxes, bordered/flipped boards and pages without a
board; logical↔physical DPI/multi-monitor mapping; GUI app flows (calibration
cancel/failure restoring state, sync cancel/error, auto-resync refusing to
guess, panel hiding); worker startup/resync/orientation recovery. Real-screen
accuracy is manual: calibrate on lichess/chess.com start position and play
moves.

## Boundaries
- Always: keep overlay click-through; never click/type into other apps;
  tests before declaring done.
- Ask first: changing engine depth/time defaults, adding dependencies.
- Never: inject into/modify chess sites, automate moves on the site.

## Success Criteria
- [x] `python -m pytest tests -q` passes (114 tests).
- [x] `--demo` prints top-4 analysis of start position from bundled Stockfish.
- [x] GUI launches; calibrate → recognition matches a real board's start FEN.
- [x] After a detected move on my turn, a labelled arrow appears within ~1s.
- [x] Playing a known blunder in a test position flashes a red Blunder verdict.
- [x] Dark dashboard panel with an icon rail and a **Board** toggle that hides
  and restores the mini-board (both colours, mirrored for Black).
- [x] Sync is multi-frame: it drops a polluted frame (arrow overlay, animation,
  dragging piece), rejects a board that never settles, an off-screen
  calibration box, a black capture and any position with an unreadable square;
  it replays reachable moves from the tracked board without a dialog and flips
  orientation automatically when the site does.
- [x] Calibration works from a loose box on a busy page and with a board
  border/coordinates included: the inner 8×8 grid is located and trimmed,
  bottom colour corrects a mis-clicked orientation, and cancel/failure restores
  the panel, overlay, prior calibration and worker watching.
- [x] Black side in **Auto**: a board that flips to Black mid-session is
  detected, the auto side follows the side at the bottom, White's first pawn
  move is tracked and arrows appear for Black.
- [x] Lost tracking recovers without a button: two unexplained stable frames
  trigger an automatic multi-frame re-read, periodic retries cover a still
  moving/ambiguous board within a 3-per-30s budget, and the worker continues
  from the re-read position.

Verified on a real 1920×1080 desktop: calibration taken from a live screenshot
of a busy fake site (loose box including border, mis-clicked orientation
auto-corrected, overlay aligned, panel parked off board), Black-side auto-Sync
after White's first pawn move with legal arrow, own move judged, manual Sync
replaying two plies without a dialog, cancelled calibration resuming the
worker, plus capture-exclusion self-test, panel over the board, off-screen box,
automatic recovery after an unexplained screen jump and hotkey actions.
114 headless tests; 288-case realistic SVG piece-theme/fit probe and 17-case
busy/clean fit probe pass. Remaining manual check: a real chess.com/lichess
board with its own piece theme.

## Out of Scope (Deferred)
- Auto board detection reliability (manual drag is primary) · 3D boards ·
  move input automation · opening-book names · multi-board/two-windows.

## Open Questions (defaults chosen so V1 can ship — correct in panel/README)
- Default thinking time 0.4s/move? · Show top-3 arrows or only best? (default: best thick + alt arrows thin, toggle)
