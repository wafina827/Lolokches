"""Synthetic board renderer shared by recogniser and pipeline tests."""
import chess
import cv2
import numpy as np

from chess_overlay.recognizer import Geometry, Recognizer

LIGHT = (181, 217, 240)   # BGR of chess.com-ish cream
DARK = (99, 136, 181)     # BGR of chess.com-ish brown
WHITE_PIECE = (245, 245, 245)
BLACK_PIECE = (35, 35, 35)


def draw_piece(img, cx, cy, s, piece_type, white):
    fill = WHITE_PIECE if white else BLACK_PIECE
    edge = BLACK_PIECE if white else WHITE_PIECE
    r = int(s * 0.30)
    th = max(1, int(s * 0.03))
    if piece_type == chess.PAWN:
        cv2.circle(img, (cx, cy), r, fill, -1)
        cv2.circle(img, (cx, cy), r, edge, th)
    elif piece_type == chess.ROOK:
        half = int(s * 0.26)
        cv2.rectangle(img, (cx - half, cy - half), (cx + half, cy + half), fill, -1)
        cv2.rectangle(img, (cx - half, cy - half), (cx + half, cy + half), edge, th)
        for i in (-1, 0, 1):
            x = cx + i * int(half * 0.6)
            cv2.rectangle(img, (x - 4, cy - half - int(s * 0.08)), (x + 4, cy - half),
                          fill, -1)
    elif piece_type == chess.KNIGHT:
        pts = np.array([[cx, cy - int(s * 0.30)], [cx - int(s * 0.28), cy + int(s * 0.26)],
                        [cx + int(s * 0.30), cy + int(s * 0.18)]], np.int32)
        cv2.fillPoly(img, [pts], fill)
        cv2.polylines(img, [pts], True, edge, th)
    elif piece_type == chess.BISHOP:
        pts = np.array([[cx, cy - int(s * 0.29)], [cx + int(s * 0.24), cy],
                        [cx, cy + int(s * 0.28)], [cx - int(s * 0.24), cy]], np.int32)
        cv2.fillPoly(img, [pts], fill)
        cv2.polylines(img, [pts], True, edge, th)
    elif piece_type == chess.QUEEN:
        pts = np.array([[cx - int(s * 0.30), cy + int(s * 0.18)],
                        [cx - int(s * 0.30), cy - int(s * 0.10)],
                        [cx - int(s * 0.14), cy + int(s * 0.04)],
                        [cx, cy - int(s * 0.28)],
                        [cx + int(s * 0.14), cy + int(s * 0.04)],
                        [cx + int(s * 0.30), cy - int(s * 0.10)],
                        [cx + int(s * 0.30), cy + int(s * 0.18)]], np.int32)
        cv2.fillPoly(img, [pts], fill)
        cv2.polylines(img, [pts], True, edge, th)
        cv2.rectangle(img, (cx - int(s * 0.26), cy + int(s * 0.16)),
                      (cx + int(s * 0.26), cy + int(s * 0.28)), fill, -1)
    elif piece_type == chess.KING:
        arm = int(s * 0.10)
        ln = int(s * 0.30)
        cv2.line(img, (cx - ln, cy - int(s * 0.02)), (cx + ln, cy - int(s * 0.02)),
                 fill, arm + 2)
        cv2.line(img, (cx, cy - ln), (cx, cy + int(s * 0.22)), fill, arm + 2)
        cv2.line(img, (cx, cy - ln), (cx, cy + int(s * 0.22)), edge, max(1, th - 1))
        cv2.circle(img, (cx, cy - int(s * 0.02)), int(s * 0.13), fill, -1)
        cv2.rectangle(img, (cx - int(s * 0.20), cy + int(s * 0.18)),
                      (cx + int(s * 0.20), cy + int(s * 0.28)), fill, -1)
        cv2.rectangle(img, (cx - int(s * 0.20), cy + int(s * 0.18)),
                      (cx + int(s * 0.20), cy + int(s * 0.28)), edge, th)


def render(board, size=640, flipped=False, highlight=()):
    img = np.zeros((size, size, 3), np.uint8)
    s = size / 8
    for row in range(8):
        for col in range(8):
            x0, y0 = int(col * s), int(row * s)
            color = LIGHT if (row + col) % 2 == 0 else DARK
            cv2.rectangle(img, (x0, y0), (int((col + 1) * s), int((row + 1) * s)), color, -1)
    for sq in highlight:
        file, rank = chess.square_file(sq), chess.square_rank(sq)
        col = 7 - file if flipped else file
        row = rank if flipped else 7 - rank
        overlay = img.copy()
        cv2.rectangle(overlay, (int(col * s), int(row * s)),
                      (int((col + 1) * s), int((row + 1) * s)), (60, 220, 240), -1)
        cv2.addWeighted(overlay, 0.45, img, 0.55, 0, img)
    for sq, piece in board.piece_map().items():
        file, rank = chess.square_file(sq), chess.square_rank(sq)
        col = 7 - file if flipped else file
        row = rank if flipped else 7 - rank
        draw_piece(img, int((col + 0.5) * s), int((row + 0.5) * s), s,
                   piece.piece_type, piece.color == chess.WHITE)
    return img


def make_recognizer(size=640, flipped=False):
    rec = Recognizer(Geometry(0, 0, size, size), flipped)
    rec.learn_from_start(render(chess.Board(), size, flipped))
    return rec
