#!/usr/bin/env python3
# gobblet_forward_terminal.py
#
# 3x3「移動禁止ゴブレットゴブラーズ」の到達可能局面を初期盤面から
# 深さ優先探索し、終局局面をSQLiteデータベースに保存する。
#
# 盤面表現:
#   board = (small, medium, large)
#   各層は9要素タプル。0=空、1=先手、2=後手。
#
# ルール:
#   ・各プレイヤーは各サイズ2個ずつ持つ。
#   ・大きいコマは小さいコマを覆える。
#   ・同じサイズ以下のコマがあるマスには置けない。
#   ・置いたコマは移動・除去できない。
#   ・表面に3個並べた時点で終局。
#   ・手番のプレイヤーに合法手がなければ、そのプレイヤーの負け。
#   ・両者の持ち駒がなくなり、勝者もいなければ引き分け。
#
# 注意:
#   ルールを変更した場合は、以前のDBを流用せず新しいDBを使用すること。

import argparse
import itertools
import sqlite3
import time

BOARD_CELLS = 9
PIECES_PER_SIZE = 2

SMALL = 0
MEDIUM = 1
LARGE = 2

EMPTY = 0
PLAYER1 = 1
PLAYER2 = 2

LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)

SIZE_NAMES = ("small", "medium", "large")


def create_empty_board():
    """空の盤面を返す。"""
    empty_layer = (0,) * BOARD_CELLS
    return (empty_layer, empty_layer, empty_layer)


def get_top_view(board):
    """
    各マスの最上面を返す。
    戻り値は (size, player) の9要素タプル。
    空マスは (-1, 0)。
    """
    top = []
    for pos in range(BOARD_CELLS):
        found = (-1, EMPTY)
        for size in (LARGE, MEDIUM, SMALL):
            player = board[size][pos]
            if player != EMPTY:
                found = (size, player)
                break
        top.append(found)
    return tuple(top)


def get_piece_count(board, player, size):
    """ 特定のプレイヤーが盤面に置いている特定サイズの個数。"""
    return board[size].count(player)


def get_remaining_count(board, player, size):
    """特定のプレイヤーの特定サイズの残り個数。"""
    return PIECES_PER_SIZE - get_piece_count(board, player, size)


def get_placed_count(board):
    """盤面に置かれているコマの総数。"""
    return sum(layer.count(PLAYER1) + layer.count(PLAYER2)
               for layer in board)


def get_current_player(board):
    """
    初期状態を先手とし、配置数の偶奇から手番を求める。
    このプログラムではパスを認めず、合法手がなければその時点で終局する。
    """
    return PLAYER1 if get_placed_count(board) % 2 == 0 else PLAYER2


def get_winners(board):
    """表面に3個並べているプレイヤーの集合を返す。"""
    top = get_top_view(board)
    winners = set()

    for i, j, k in LINES:
        player = top[i][1]
        if player != EMPTY and top[j][1] == player and top[k][1] == player:
            winners.add(player)

    return winners


def get_legal_moves(board, player):
    """
    合法手を列挙する。
    各手は (size, position)。
    sizeはSMALL/MEDIUM/LARGE、positionは0～8。
    """
    top = get_top_view(board)
    moves = []

    for size in (SMALL, MEDIUM, LARGE):
        if get_remaining_count(board, player, size) <= 0:
            continue

        for pos in range(BOARD_CELLS):
            top_size, _top_player = top[pos]
            if top_size < size:
                moves.append((size, pos))

    return moves


def check_terminal(board):
    """
    終局判定。
    戻り値:
      None       : 非終局
      (winner, reason): 終局
    winnerは1=先手、2=後手、0=引き分け。
    """
    winners = get_winners(board)

    # 正しい手順で生成した盤面では同時勝利は発生しない想定。
    # 万一発生した場合は、通常の勝敗として扱わず異常状態とする。
    if len(winners) > 1:
        raise ValueError("両プレイヤーが同時に勝利している盤面を検出しました")

    if len(winners) == 1:
        return (next(iter(winners)), "three_in_a_row")

    # 両者とも全コマを使い切っている場合
    p1_remaining = sum(get_remaining_count(board, PLAYER1, s)
                       for s in (SMALL, MEDIUM, LARGE))
    p2_remaining = sum(get_remaining_count(board, PLAYER2, s)
                       for s in (SMALL, MEDIUM, LARGE))

    if p1_remaining == 0 and p2_remaining == 0:
        return (0, "both_out_of_pieces")

    # 次の手番のプレイヤーが合法手を持たない場合は負け。
    current_player = get_current_player(board)
    if not get_legal_moves(board, current_player):
        return (3 - current_player, "no_legal_move")

    return None


def place_piece(board, player, size, pos):
    """
    コマを1個置いた新しい盤面を返す。
    不正な手であればValueError。
    元のboardは変更しない。
    """
    if player not in (PLAYER1, PLAYER2):
        raise ValueError("playerは1または2でなければなりません")
    if size not in (SMALL, MEDIUM, LARGE):
        raise ValueError("sizeが不正です")
    if not 0 <= pos < BOARD_CELLS:
        raise ValueError("positionは0～8でなければなりません")

    if check_terminal(board) is not None:
        raise ValueError("終局盤面にはコマを置けません")

    if player != get_current_player(board):
        raise ValueError("現在の手番と異なるプレイヤーです")

    if (size, pos) not in get_legal_moves(board, player):
        raise ValueError("そのコマはそのマスに置けません")

    new_layers = [list(layer) for layer in board]
    new_layers[size][pos] = player

    return tuple(tuple(layer) for layer in new_layers)


def generate_symmetries():
    """3x3盤面の回転・反転に対応する8種類の座標変換を生成する。"""
    def rotate_once(pos):
        row, col = divmod(pos, 3)
        return col * 3 + (2 - row)

    def reflect_horizontal(pos):
        row, col = divmod(pos, 3)
        return row * 3 + (2 - col)

    identity = list(range(9))
    rotations = [identity]
    for _ in range(3):
        rotations.append([rotate_once(p) for p in rotations[-1]])

    permutations = []
    seen = set()
    for rotation in rotations:
        for reflected in (False, True):
            perm = ([reflect_horizontal(p) for p in rotation]
                    if reflected else rotation)
            key = tuple(perm)
            if key not in seen:
                seen.add(key)
                permutations.append(tuple(perm))

    return tuple(permutations)


SYMMETRIES = generate_symmetries()


def transform_board(board, permutation):
    """座標変換した盤面を返す。"""
    return tuple(
        tuple(layer[permutation[pos]] for pos in range(BOARD_CELLS))
        for layer in board
    )


def encode_board(board):
    """
    3層×9マスを3進数として整数化する。
    3^27未満なのでSQLiteの符号付き64bit整数に収まる。
    """
    value = 0
    for layer in board:
        for cell in layer:
            value = value * 3 + cell
    return value


def canonical_board_key(board):
    """8種類の対称変換のうち、最小の整数表現を返す。"""
    return min(
        encode_board(transform_board(board, perm))
        for perm in SYMMETRIES
    )


def format_board(board):
    """盤面を人間が確認しやすい文字列にする。"""
    symbols = {
        (SMALL, PLAYER1): "s", (MEDIUM, PLAYER1): "m",
        (LARGE, PLAYER1): "l",
        (SMALL, PLAYER2): "S", (MEDIUM, PLAYER2): "M",
        (LARGE, PLAYER2): "L",
    }

    top = get_top_view(board)
    rows = []
    for row in range(3):
        cells = []
        for col in range(3):
            pos = row * 3 + col
            size, player = top[pos]
            if player == EMPTY:
                cells.append(".")
            else:
                cells.append(symbols[(size, player)])
        rows.append(" ".join(cells))

    return "\n".join(rows)


def init_database(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS visited (
            canonical INTEGER PRIMARY KEY
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS terminals (
            canonical INTEGER PRIMARY KEY,
            winner INTEGER NOT NULL,
            reason TEXT NOT NULL,
            representative_board TEXT NOT NULL,
            placed_count INTEGER NOT NULL
        )
    """)
    conn.commit()


class ForwardEnumerator:
    def __init__(self, conn, commit_interval=10000, progress_interval=100000):
        self.conn = conn
        self.commit_interval = commit_interval
        self.progress_interval = progress_interval
        self.visited_count = 0
        self.terminal_count = 0
        self.skipped_count = 0
        self.last_commit_count = 0
        self.started = time.time()

    def visit(self, board):
        """盤面を訪問済みとして登録。新規ならTrue。"""
        key = canonical_board_key(board)
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO visited(canonical) VALUES(?)",
            (key,)
        )

        if cur.rowcount == 0:
            self.skipped_count += 1
            return False

        self.visited_count += 1
        return True

    def save_terminal(self, board, terminal):
        winner, reason = terminal
        key = canonical_board_key(board)
        board_text = ";".join(
            "".join(str(cell) for cell in layer)
            for layer in board
        )

        self.conn.execute(
            """
            INSERT OR IGNORE INTO terminals
                (canonical, winner, reason, representative_board, placed_count)
            VALUES (?, ?, ?, ?, ?)
            """,
            (key, winner, reason, board_text, get_placed_count(board))
        )
        self.terminal_count += 1

    def maybe_commit_and_report(self):
        if self.visited_count - self.last_commit_count >= self.commit_interval:
            self.conn.commit()
            self.last_commit_count = self.visited_count

        if self.visited_count % self.progress_interval == 0:
            elapsed = time.time() - self.started
            print(
                f"visited={self.visited_count:,}, "
                f"terminals={self.terminal_count:,}, "
                f"duplicates={self.skipped_count:,}, "
                f"elapsed={elapsed:.1f}s",
                flush=True
            )

    def dfs(self, board):
        if not self.visit(board):
            return

        terminal = check_terminal(board)
        if terminal is not None:
            self.save_terminal(board, terminal)
            self.maybe_commit_and_report()
            return

        player = get_current_player(board)
        moves = get_legal_moves(board, player)

        for size, pos in moves:
            next_board = place_piece(board, player, size, pos)
            self.dfs(next_board)

        self.maybe_commit_and_report()

    def run(self):
        self.dfs(create_empty_board())
        self.conn.commit()

        elapsed = time.time() - self.started
        print("\n探索終了")
        print(f"新規訪問局面数 : {self.visited_count:,}")
        print(f"終局局面数     : {self.terminal_count:,}")
        print(f"重複局面数     : {self.skipped_count:,}")
        print(f"経過時間       : {elapsed:.1f}秒")


def main():
    parser = argparse.ArgumentParser(
        description="移動禁止ゴブレットゴブラーズの到達可能な終局盤面を列挙する"
    )
    parser.add_argument("--db", default="gobblet_forward_terminals.db",
                        help="SQLiteデータベースのファイル名")
    parser.add_argument("--commit-interval", type=int, default=10000,
                        help="この新規局面数ごとにDBへコミット")
    parser.add_argument("--progress-interval", type=int, default=100000,
                        help="この新規局面数ごとに進捗を表示")
    parser.add_argument("--reset", action="store_true",
                        help="既存のvisited/terminalsテーブルを削除して最初から実行")
    args = parser.parse_args()

    if args.commit_interval <= 0 or args.progress_interval <= 0:
        parser.error("intervalは正の整数にしてください")

    conn = sqlite3.connect(args.db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")

    if args.reset:
        conn.execute("DROP TABLE IF EXISTS visited")
        conn.execute("DROP TABLE IF EXISTS terminals")

    init_database(conn)

    print(f"DB: {args.db}")
    print("探索を開始します。", flush=True)

    try:
        enumerator = ForwardEnumerator(
            conn,
            commit_interval=args.commit_interval,
            progress_interval=args.progress_interval
        )
        enumerator.run()
    finally:
        conn.close()


if __name__ == "__main__":
    main()
