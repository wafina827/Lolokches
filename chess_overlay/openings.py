"""Opening book: user-pickable opening lines with UCI/SAN sequences.

Follows only the *selected* opening line; both sides' plies accumulate in the
same history, so the book works whether we play White or Black.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Opening:
    name: str          # e.g. "Queen's Gambit"
    name_id: str       # settings key, e.g. "gambit_ratu"
    eco: str           # ECO code(s), e.g. "D06-D69"
    moves_uci: list    # book line in UCI
    moves_san: list    # same line in SAN (display only)
    color: str         # "white" or "black" — who initiates (display only)


OPENINGS: list[Opening] = [
    Opening("Queen's Gambit", "gambit_ratu", "D06-D69",
            ["d2d4", "d7d5", "c2c4"], ["d4", "d5", "c4"], "white"),
    Opening("King's Gambit", "gambit_raja", "C30-C39",
            ["e2e4", "e7e5", "f2f4"], ["e4", "e5", "f4"], "white"),
    Opening("Sicilian", "sisilia", "B20-B99",
            ["e2e4", "c7c5"], ["e4", "c5"], "black"),
    Opening("French", "pertahanan_prancis", "C00-C19",
            ["e2e4", "e7e6"], ["e4", "e6"], "black"),
    Opening("Caro-Kann", "pertahanan_caro_kann", "B10-B19",
            ["e2e4", "c7c6"], ["e4", "c6"], "black"),
    Opening("English", "pembukaan_inggris", "A10-A39",
            ["c2c4"], ["c4"], "white"),
    Opening("Ruy Lopez", "ruy_lopez", "C60-C99",
            ["e2e4", "e7e5", "g1f3", "b8c6", "f1b5"],
            ["e4", "e5", "Nf3", "Nc6", "Bb5"], "white"),
    Opening("Italian", "italia", "C50-C59",
            ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4"],
            ["e4", "e5", "Nf3", "Nc6", "Bc4"], "white"),
    Opening("Scandinavian", "skandinavia", "B01",
            ["e2e4", "d7d5"], ["e4", "d5"], "black"),
    Opening("Dutch", "belanda", "A80-A99",
            ["d2d4", "f7f5"], ["d4", "f5"], "black"),
]


def find_opening(played_uci_moves: list) -> Opening | None:
    """Return the Opening whose moves_uci starts with played_uci_moves.

    played is a prefix of the book line. When several openings match, return
    the one with the longest moves_uci; tie-break by order in OPENINGS.
    """
    best: Opening | None = None
    best_len = -1
    for opening in OPENINGS:
        line = opening.moves_uci
        if (len(line) >= len(played_uci_moves)
                and all(line[i] == played_uci_moves[i]
                        for i in range(len(played_uci_moves)))):
            if len(line) > best_len:
                best = opening
                best_len = len(line)
    return best


def next_book_move(opening: Opening, played_uci_moves: list) -> str | None:
    """Return the next UCI move in opening's line after played, or None."""
    if len(played_uci_moves) < len(opening.moves_uci):
        return opening.moves_uci[len(played_uci_moves)]
    return None


def is_in_book(played_uci_moves: list,
               opening: Opening | None = None) -> bool:
    """True iff played is a prefix of a book line.

    With `opening=None` (default) checks every book via find_opening, keeping
    the old behaviour (empty list → True). With an `opening` given, checks the
    prefix only against that opening's moves_uci.
    """
    if opening is None:
        return find_opening(played_uci_moves) is not None
    line = opening.moves_uci
    return (len(line) >= len(played_uci_moves)
            and all(line[i] == played_uci_moves[i]
                    for i in range(len(played_uci_moves))))
