# Spec: Chess opening detection + opening arrows

**Location:** `C:\Users\talan\Downloads\cheatenginev2\SPEC_OPENING.md`
**Audience:** silverWolf (coder). Do not write code yet — implement from this spec.
**Status:** Draft (ready to implement)

---

## Overview

Add a user-pickable opening book (Queen's Gambit, King's Gambit, Sicilian, French, Caro-Kann, English, Ruy Lopez, Italian, Scandinavian, Dutch) to the Chess Screen Coach panel; while the played moves stay inside the chosen book line, draw a single gold "BUKU" arrow for the next book move instead of the engine's best arrow; when the opponent leaves the book or the book ends, fall back to engine arrows. Default is "Engine only".

---

## Data model — new module `chess_overlay/openings.py`

### `Opening` dataclass

```text
Opening(
  name: str,          # e.g. "Queen's Gambit"
  name_id: str,       # Indonesian id used as settings key, e.g. "gambit_raja"
  eco: str,           # ECO code(s), e.g. "C30-C39"
  moves_uci: list[str],   # book line in UCI, e.g. ["e2e4","e7e5","f2f4"]
  moves_san: list[str],   # same line in SAN, for display only
  color: str,         # "white" or "black" — who initiates the opening (display only)
)
```

`color` is informational only. Book following uses the UCI sequence regardless of which side we play.

### `OPENINGS` list

The 10 openings from remielle's verified JSON. Encode exactly these sequences (if remielle's JSON differs from the standard prefixes below, use remielle's sequences verbatim):

| # | name | name_id | eco | color | moves_uci | moves_san |
|---|------|---------|-----|-------|-----------|-----------|
| 1 | Queen's Gambit | gambit_ratu | D06-D69 | white | d2d4 d7d5 c2c4 | d4 d5 c4 |
| 2 | King's Gambit | gambit_raja | C30-C39 | white | e2e4 e7e5 f2f4 | e4 e5 f4 |
| 3 | Sicilian | sisilia | B20-B99 | black | e2e4 c7c5 | e4 c5 |
| 4 | French | pertahanan_prancis | C00-C19 | black | e2e4 e7e6 | e4 e6 |
| 5 | Caro-Kann | pertahanan_caro_kann | B10-B19 | black | e2e4 c7c6 | e4 c6 |
| 6 | English | pembukaan_inggris | A10-A39 | white | c2c4 | c4 |
| 7 | Ruy Lopez | ruy_lopez | C60-C99 | white | e2e4 e7e5 g1f3 b8c6 f1b5 | e4 e5 Nf3 Nc6 Bb5 |
| 8 | Italian | italia | C50-C59 | white | e2e4 e7e5 g1f3 b8c6 f1c4 | e4 e5 Nf3 Nc6 Bc4 |
| 9 | Scandinavian | skandinavia | B01 | black | e2e4 d7d5 | e4 d5 |
| 10 | Dutch | belanda | A80-A99 | black | d2d4 f7f5 | d4 f5 |

Order in `OPENINGS` is the tie-break for `find_opening`.

### Functions

**`find_opening(played_uci_moves: list[str]) -> Opening | None`**

Given the sequence of UCI moves played so far, return the `Opening` whose `moves_uci` starts with that exact sequence (played is a prefix of the book line). If several openings share the prefix (e.g. Italian vs Ruy Lopez before they diverge), return the one with the longest `moves_uci`; tie-break by order in `OPENINGS`. Return `None` when no opening matches (played diverged from every book).

**`next_book_move(opening: Opening, played_uci_moves: list[str]) -> str | None`**

Return `opening.moves_uci[len(played)]` if `len(played) < len(opening.moves_uci)`, else `None` (book exhausted). Caller must verify `played` is a prefix of `opening.moves_uci` first (use `find_opening`).

**`is_in_book(played_uci_moves: list[str]) -> bool`**

`True` iff `find_opening(played) is not None`. Empty list is a prefix of every book → `True`.

**Helper: board history → UCI list**

`[m.uci() for m in board.move_stack]` — every move pushed to `self.board` is appended to a tracked history list (see worker).

---

## Worker changes — `chess_overlay/worker.py`

### New state

In `__init__`:
- `self.settings["opening"] = None` — `None` = engine only, otherwise a `name_id`.
- `self._history: list[str] = []` — UCI moves pushed to `self.board` since last reset/sync.

### `update_settings(**kwargs)` (modify)

Already accepts arbitrary keys and filters `None`. Add `"opening"` to the keys that trigger `self.request_analysis()` so changing the opening re-draws arrows immediately:

```text
if "mode" in kwargs or "arrows" in kwargs or "opening" in kwargs:
    self.request_analysis()
```

### `reset_board(board)` (modify)

Reset `self._history = []` alongside the existing cache resets. A synced/reset board starts with empty history → not in book → engine until a new book prefix is built.

### `_apply_detected_move(move)` (modify)

After `self.board.push(move)`, append `move.uci()` to `self._history`. This tracks both our moves and the opponent's moves (both sides follow the same book line).

### `_analyse_current()` (modify)

Before the Stockfish block, resolve the book:

1. `opening_id = self._cfg("opening")`
2. `history = list(self._history)`
3. `selected = None`; if `opening_id`: `selected = next((o for o in OPENINGS if o.name_id == opening_id), None)`
4. `in_book = selected is not None and history is a prefix of selected.moves_uci`
   - Check prefix by comparing element-wise; do NOT use `find_opening` here — we follow only the user's selected opening, not any matching book.
5. `next_uci = selected.moves_uci[len(history)] if in_book and len(history) < len(selected.moves_uci) else None`

**Book path** (`next_uci is not None`): skip Stockfish for arrows. Build payload:

```text
book_arrow = {
  "from_sq": chess.parse_square(next_uci[:2]),
  "to_sq": chess.parse_square(next_uci[2:4]),
  "color": "#fbbf24",   # gold, distinct from engine label colors
  "tag": "BUKU",
  "weight": 1.0,
}
payload = {"arrows": [book_arrow], "candidates": [], "fen": self.board.fen(),
           "my_turn": ..., "turn": ..., "note": "",
           "opening": {"name": selected.name, "in_book": True, "next_move": next_uci}}
self.analysis_ready.emit(payload); return
```

- `candidates: []` is intentional (engine skipped while in book). Panel already renders "—" for empty candidates.
- Book arrow replaces engine arrow — never both.

**Engine path** (default): existing logic unchanged, but add opening info to the payload:

```text
payload["opening"] = {"name": selected.name if selected else None,
                      "in_book": False, "next_move": None}
```

Emit as before.

`my_turn`/`turn` logic unchanged (arrows still only on the tracked player's turn via `_is_analysis_turn`). History still accumulates on opponent turns.

---

## Panel changes — `chess_overlay/panel.py`

### New dropdown in settings card (`_build_settings_card`)

Add a `QComboBox` "Pembukaan / Opening" with items:
- `"Engine only"` → `None`
- then one item per opening showing `opening.name`, keyed by `opening.name_id`.

Store a parallel list `self._opening_items = [(label, name_id_or_None), ...]` so `_emit_settings` can map selection → `name_id`.

Connect `currentIndexChanged → self._emit_settings`.

Add below the grid a small `QLabel` (object name e.g. "muted") showing the current opening + in-book status, e.g. `"Pembukaan: Sicilian — dalam buku"` / `"Opening: Sicilian — in book"` / `"Opening: Engine only"`. Update it from `set_analysis` (see below).

### `_emit_settings` (modify)

Emit `settings_changed` dict including `"opening"`:
- index 0 ("Engine only") → `"opening": None`
- else → `"opening": <name_id of selected>`

Keep existing keys (`mode`, `arrows`, `think_time`).

### `set_analysis(payload)` (modify)

Read `payload.get("opening")`:
- `opening = payload.get("opening") or {}`
- `name = opening.get("name")`; `in_book = opening.get("in_book", False)`
- Update the new status label: `"Opening: {name} — in book"` if in_book and name, `"Opening: {name}"` if not in_book, `"Opening: Engine only"` when name is None.

No change to arrow/table rendering beyond what the worker sends.

---

## main.py wiring — `main.py`

`_on_settings(settings)` already calls `self.worker.update_settings(**settings)`, which is key-agnostic and already handles `"opening"`. **No code change required in main.py.** Confirm `update_settings` passes `"opening"` through to the worker (it does via `self.settings.update`).

---

## Edge cases

1. **User picks "King's Gambit" but plays 1.e4 e5 2.Nf3 (`g1f3`) instead of `f2f4`.** History `[e2e4,e7e5,g1f3]` is not a prefix of KG `[e2e4,e7e5,f2f4]` → `in_book = False` → engine arrows (exit book).
2. **Italian vs Ruy Lopez share `e2e4 e7e5 g1f3 b8c6` then diverge (`f1c4` vs `f1b5`).** Worker follows only the *selected* opening, so at the shared prefix it shows the selected book's 5th move; after the divergence move is played, only the matching book continues (the other no longer prefixes). `find_opening` tie-break (longest book, then `OPENINGS` order) only matters for the any-opening helper, not for worker gating.
3. **Queen's Gambit ↔ English transpose.** Each opening is a fixed UCI list; we follow only the selected one. Once the selected book is exhausted (`next_book_move == None`) → engine. Transposition does not re-enter a different book.
4. **Book exhausted.** `in_book` may be `True` but `next_uci == None` → fall back to engine arrows (do not show a stale book arrow).
5. **Both sides use the same book line.** `self._history` accumulates every ply from both colors; `next_book_move` indexes by `len(history)`, so the book is followed whether we play White or Black.
6. **Side mode (Auto/White/Black/Both) independent of opening.** `opening` is a separate setting; book arrow still subject to the existing `_is_analysis_turn` gate (arrow only when it is the tracked player's turn).
7. **Default.** `opening = None` ("Engine only") → engine arrows always, `payload["opening"] = {name: None, in_book: False, next_move: None}`.
8. **Sync / reset mid-game.** `reset_board` clears `_history`; synced board starts empty → engine until a new book prefix forms from the start position (not possible from an arbitrary mid-game sync; acceptable limitation).

---

## Acceptance criteria (testable)

1. `find_opening(["e2e4","e7e5","f2f4"])` returns the King's Gambit `Opening`.
2. `find_opening(["e2e4","e7e5","g1f3"])` does **not** return King's Gambit (third move diverges).
3. `next_book_move(king_gambit, ["e2e4","e7e5"])` == `"f2f4"`; `next_book_move(king_gambit, ["e2e4","e7e5","f2f4"])` == `None`.
4. `is_in_book([])` is `True`; `is_in_book(["e2e4","e7e5","g1f3"])` for the King's Gambit context is `False` (not a prefix of KG).
5. Worker with `opening="gambit_raja"` and history `["e2e4","e7e5"]`: `analysis_ready` payload `arrows[0]` == `{"from_sq": parse_square("f2"), "to_sq": parse_square("f4"), "color": "#fbbf24", "tag": "BUKU", "weight": 1.0}`, `candidates == []`, `opening == {"name": "King's Gambit", "in_book": True, "next_move": "f2f4"}`.
6. Worker with `opening="gambit_raja"` and history `["e2e4","e7e5","g1f3"]`: payload arrows are engine arrows (not `#fbbf24` / "BUKU"), `opening["in_book"] == False`.
7. Panel settings dropdown contains "Engine only" + 10 opening names; selecting an opening emits `settings_changed` with `"opening"` equal to its `name_id`; "Engine only" emits `None`.
8. `worker.update_settings(opening="...")` accepts the key and triggers a re-analysis.
9. Default `self.settings["opening"] == None`; default engine behavior unchanged when no opening selected.
10. After opponent plays outside the selected book, subsequent analysis payloads use engine arrows (exit book), and `opening["in_book"] == False`.
