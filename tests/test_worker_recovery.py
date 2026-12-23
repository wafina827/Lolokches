"""Worker recovery: orientation flips and automatic re-sync requests."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import chess
import pytest

from chess_overlay.tracker import observed_from_board
from chess_overlay.worker import CoachWorker
from synth import make_recognizer, render

ENGINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "engine", "stockfish.exe")


def feed(worker, image, frames: int = 4):
    """Stable frames, as if the same screen was captured repeatedly."""
    for _ in range(frames):
        worker._handle_frame(image)


def new_worker(mode: str = "auto", flipped: bool = False) -> CoachWorker:
    worker = CoachWorker(ENGINE, make_recognizer(flipped=flipped))
    worker.update_settings(mode=mode, tolerance=1)
    worker.reset_board(chess.Board())
    return worker


def test_worker_asks_for_a_resync_when_a_change_cannot_be_explained():
    worker = new_worker()
    asked = []
    worker.resync_needed.connect(lambda: asked.append(True))

    # Two missing pawns can't be produced by any legal move (even with the
    # one-square recognition tolerance).
    impossible = chess.Board()
    impossible.remove_piece_at(chess.A2)
    impossible.remove_piece_at(chess.H2)
    feed(worker, render(impossible))

    assert asked == [True]
    assert worker.board == chess.Board()          # nothing guessed


def test_worker_waits_for_a_second_frame_before_resyncing():
    """A one-frame glitch must not trigger a capture; a persistent one must."""
    worker = new_worker()
    asked = []
    worker.resync_needed.connect(lambda: asked.append(True))

    impossible = chess.Board()
    impossible.remove_piece_at(chess.A2)
    impossible.remove_piece_at(chess.H2)
    feed(worker, render(impossible), frames=3)     # first miss only
    assert asked == []

    feed(worker, render(impossible), frames=1)     # same reading again -> resync
    assert asked == [True]


def test_worker_adopts_a_flipped_board_and_auto_follows_black():
    worker = new_worker(mode="auto", flipped=False)
    flips = []
    worker.orientation_changed.connect(flips.append)

    board = chess.Board()
    board.push_uci("e2e4")                        # White moved; Black to move
    feed(worker, render(board, flipped=True))      # Black at the bottom

    assert worker.recognizer.flipped is True
    assert flips and flips[-1] is True
    assert worker.board.fen().split()[0] == board.fen().split()[0]
    assert worker.my_color() == chess.BLACK        # auto follows the bottom side


def test_worker_does_not_flip_on_a_normal_upright_move():
    worker = new_worker(mode="black", flipped=False)
    board = chess.Board()
    board.push_uci("e2e4")
    feed(worker, render(board))

    assert worker.recognizer.flipped is False
    assert worker.board.fen().split()[0] == board.fen().split()[0]


def test_worker_resets_the_miss_counter_after_a_good_frame():
    worker = new_worker()
    asked = []
    worker.resync_needed.connect(lambda: asked.append(True))

    impossible = chess.Board()
    impossible.remove_piece_at(chess.A2)
    impossible.remove_piece_at(chess.H2)
    feed(worker, render(impossible), frames=3)     # one miss
    assert worker._misses == 1

    board = chess.Board()
    board.push_uci("e2e4")
    feed(worker, render(board))                    # explained again
    assert worker._misses == 0 and worker._miss_reading is None
    assert asked == []


def test_worker_adopts_a_board_that_flips_while_the_position_is_idle():
    worker = new_worker(mode="auto", flipped=False)
    board = chess.Board()
    board.push_uci("e2e4")
    board.push_uci("e7e5")
    worker.reset_board(board)
    flips = []
    worker.orientation_changed.connect(flips.append)

    feed(worker, render(board, flipped=True))
    assert worker.recognizer.flipped is True
    assert flips == [True]
    assert worker.board.fen() == board.fen()
    assert worker.my_color() == chess.BLACK


def test_worker_ignores_a_persistent_single_square_misread():
    """One noisy square must not ask for a resync or flip the board."""
    from synth import draw_piece
    worker = new_worker(mode="auto", flipped=False)
    asked, flips = [], []
    worker.resync_needed.connect(lambda: asked.append(True))
    worker.orientation_changed.connect(flips.append)

    img = render(chess.Board())
    draw_piece(img, int(3.5 * 80), int(3.5 * 80), 80, chess.KNIGHT, False)
    feed(worker, img, frames=5)

    assert asked == [] and flips == []
    assert worker.recognizer.flipped is False
    assert worker.board == chess.Board()
    assert worker._misses == 0


def test_worker_keeps_asking_to_resync_while_the_board_stays_unexplained():
    """If the first automatic re-read fails (e.g. still animating), retry."""
    worker = new_worker()
    asked = []
    worker.resync_needed.connect(lambda: asked.append(True))

    impossible = chess.Board()
    impossible.remove_piece_at(chess.A2)
    impossible.remove_piece_at(chess.H2)
    feed(worker, render(impossible), frames=12)

    assert asked == [True, True]
    assert worker.board == chess.Board()


def test_worker_stops_cleanly_when_stopped_during_startup():
    """A quick sync/calibration restart must not leak a booting worker thread."""
    if not os.path.exists(ENGINE):
        pytest.skip("bundled stockfish missing")
    worker = CoachWorker(ENGINE, make_recognizer())
    worker.reset_board(chess.Board())
    worker.start()
    worker.stop()
    assert worker.wait(5000)
    assert not worker.isRunning()
