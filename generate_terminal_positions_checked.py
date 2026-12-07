
#!/usr/bin/env python3
# generate_terminal_positions_checked.py
#
# 3x3 移動禁止ゴブレットゴブラーズについて、
# 1423^3 通りの全盤面を走査し、終局盤面をSQLiteに保存する。
#
# 盤面の各層:
#   a = 大コマ
#   b = 中コマ
#   c = 小コマ
#
# 各層の値:
#   0 = 空
#   1 = 先手
#   2 = 後手
#
# 終局条件:
#   1. 表面に3個並べたプレイヤーが勝利
#   2. 両者が全コマを使い切り、勝者がいなければ引き分け
#   3. 手番プレイヤーに持ち駒が残っているのに
#      合法手がなければ、そのプレイヤーの敗北
#   4. 両者同時勝利の盤面は不正として除外
#
# 注意:
#   このプログラムは全組み合わせを調べるものであり、
#   到達可能な局面だけを調べるものではない。

import argparse
import itertools
import sqlite3
import sys
import time


RADIX_FULL = 1423
PIECES_PER_PLAYER_SIZE = 2

EMPTY = 0
PLAYER1 = 1
PLAYER2 = 2

FULL_MASK = (1 << 9) - 1

LINES = [
    (0, 1, 2),
    (3, 4, 5),
    (6, 7, 8),
    (0, 3, 6),
    (1, 4, 7),
    (2, 5, 8),
    (0, 4, 8),
    (2, 4, 6),
]

LINE_MASKS = [
    sum(1 << p for p in line)
    for line in LINES
]

_single_size_states = []
_single_state_to_index = {}
_state_info = []
_SYMMETRIES = []
_TRANSFORM_INDEX = []


# --------------------------------------------------
# 単一サイズの盤面状態生成
# --------------------------------------------------

def build_single_size_states():
    """
    1サイズ分の全状態1423通りを生成する。

    各プレイヤーは同じサイズのコマを最大2個持つ。
    """
    global _single_size_states
    global _single_state_to_index

    states = []
    cells = list(range(9))

    for k in range(3):
        for l in range(3):

            for pos1 in itertools.combinations(cells, k):

                rem = [
                    p for p in cells
                    if p not in pos1
                ]

                for pos2 in itertools.combinations(rem, l):

                    arr = [0] * 9

                    for p in pos1:
                        arr[p] = PLAYER1

                    for p in pos2:
                        arr[p] = PLAYER2

                    states.append(tuple(arr))

    if len(states) != RADIX_FULL:
        raise RuntimeError(
            f"状態数が不正です: {len(states)}"
        )

    _single_size_states = states

    _single_state_to_index = {
        state: i
        for i, state in enumerate(states)
    }


# --------------------------------------------------
# 各単一サイズ状態の情報を事前計算
# --------------------------------------------------

def build_state_info():
    """
    各状態について、次の情報を事前計算する。

    occ : コマが存在するマス
    p1  : 先手のコマが存在するマス
    p2  : 後手のコマが存在するマス
    n1  : 先手のコマ数
    n2  : 後手のコマ数
    """
    global _state_info

    _state_info = []

    for state in _single_size_states:

        occ = 0
        p1 = 0
        p2 = 0

        for pos, player in enumerate(state):

            bit = 1 << pos

            if player != EMPTY:
                occ |= bit

            if player == PLAYER1:
                p1 |= bit

            elif player == PLAYER2:
                p2 |= bit

        _state_info.append({
            "occ": occ,
            "p1": p1,
            "p2": p2,
            "n1": state.count(PLAYER1),
            "n2": state.count(PLAYER2),
        })


# --------------------------------------------------
# 対称変換
# --------------------------------------------------

def generate_symmetries():

    def rotate_once(pos):
        row, col = divmod(pos, 3)
        return col * 3 + (2 - row)

    def reflect_horizontal(pos):
        row, col = divmod(pos, 3)
        return row * 3 + (2 - col)

    identity = list(range(9))

    rotations = [identity]

    for _ in range(3):
        rotations.append([
            rotate_once(p)
            for p in rotations[-1]
        ])

    perms = []
    seen = set()

    for rotation in rotations:

        for reflected in (False, True):

            if reflected:
                perm = [
                    reflect_horizontal(p)
                    for p in rotation
                ]
            else:
                perm = rotation

            key = tuple(perm)

            if key not in seen:
                seen.add(key)
                perms.append(tuple(perm))

    return perms


def build_transform_index():

    global _SYMMETRIES
    global _TRANSFORM_INDEX

    _SYMMETRIES = generate_symmetries()
    _TRANSFORM_INDEX = []

    for perm in _SYMMETRIES:

        mapping = []

        for state in _single_size_states:

            transformed = tuple(
                state[perm[pos]]
                for pos in range(9)
            )

            mapping.append(
                _single_state_to_index[transformed]
            )

        _TRANSFORM_INDEX.append(mapping)


# --------------------------------------------------
# インデックス変換
# --------------------------------------------------

def pack_full_index(a, b, c):

    return (
        (a * RADIX_FULL + b) * RADIX_FULL + c
    )


def canonical_index(a, b, c):
    """
    回転・反転した8通りの盤面のうち、
    最小の整数インデックスを返す。
    """

    best = None

    for mapping in _TRANSFORM_INDEX:

        a2 = mapping[a]
        b2 = mapping[b]
        c2 = mapping[c]

        value = pack_full_index(a2, b2, c2)

        if best is None or value < best:
            best = value

    return best


# --------------------------------------------------
# 勝利判定
# --------------------------------------------------

def has_line(mask):
    """
    ビットマスクに3個並びが存在するか。
    """
    for line_mask in LINE_MASKS:

        if mask & line_mask == line_mask:
            return True

    return False


# --------------------------------------------------
# 合法手判定
# --------------------------------------------------

def has_legal_move(
    player,
    a_info,
    b_info,
    c_info,
    empty_mask,
    medium_legal_mask,
    large_legal_mask
):
    """
    指定プレイヤーに合法手があるか調べる。

    a = 大コマ
    b = 中コマ
    c = 小コマ

    小コマ:
        空きマスに置ける

    中コマ:
        空きマス、または小コマの上に置ける

    大コマ:
        空きマス、小コマ、中コマの上に置ける
    """

    if player == PLAYER1:
        na = a_info["n1"]
        nb = b_info["n1"]
        nc = c_info["n1"]

    else:
        na = a_info["n2"]
        nb = b_info["n2"]
        nc = c_info["n2"]

    # 大コマの残りがあり、置ける場所がある
    if na < PIECES_PER_PLAYER_SIZE:
        if large_legal_mask:
            return True

    # 中コマの残りがあり、置ける場所がある
    if nb < PIECES_PER_PLAYER_SIZE:
        if medium_legal_mask:
            return True

    # 小コマの残りがあり、置ける場所がある
    if nc < PIECES_PER_PLAYER_SIZE:
        if empty_mask:
            return True

    return False


# --------------------------------------------------
# 終局判定
# --------------------------------------------------

def check_terminal(a, b, c):
    """
    全盤面に対する終局判定。

    戻り値:
        None
            非終局

        (winner, reason)
            winner:
                0 = 引き分け
                1 = 先手勝利
                2 = 後手勝利

        ("INVALID", reason)
            不正な盤面
    """

    a_info = _state_info[a]
    b_info = _state_info[b]
    c_info = _state_info[c]

    a_occ = a_info["occ"]
    b_occ = b_info["occ"]
    c_occ = c_info["occ"]

    # ----------------------------------------------
    # 各サイズの最上面を判定
    # ----------------------------------------------

    # 空きマス
    occupied = a_occ | b_occ | c_occ
    empty_mask = FULL_MASK & ~occupied

    # 中コマを置ける場所:
    # 大コマが存在しないマス
    medium_legal_mask = FULL_MASK & ~(a_occ | b_occ)

    # 大コマを置ける場所:
    # 大コマが存在しないマス
    large_legal_mask = FULL_MASK & ~a_occ

    # ----------------------------------------------
    # 表面に出ている先手・後手のコマ
    # ----------------------------------------------

    p1_top = (
        a_info["p1"]
        | (b_info["p1"] & ~a_occ)
        | (c_info["p1"] & ~(a_occ | b_occ))
    ) & FULL_MASK

    p2_top = (
        a_info["p2"]
        | (b_info["p2"] & ~a_occ)
        | (c_info["p2"] & ~(a_occ | b_occ))
    ) & FULL_MASK

    p1_wins = has_line(p1_top)
    p2_wins = has_line(p2_top)

    # ----------------------------------------------
    # 同時勝利は不正盤面
    # ----------------------------------------------

    if p1_wins and p2_wins:
        return ("INVALID", "simultaneous_winners")

    # ----------------------------------------------
    # どちらかが勝利
    # ----------------------------------------------

    if p1_wins:
        return (PLAYER1, "three_in_a_row")

    if p2_wins:
        return (PLAYER2, "three_in_a_row")

    # ----------------------------------------------
    # 両者の残りコマ数
    # ----------------------------------------------

    p1_total = (
        a_info["n1"]
        + b_info["n1"]
        + c_info["n1"]
    )

    p2_total = (
        a_info["n2"]
        + b_info["n2"]
        + c_info["n2"]
    )

    # ----------------------------------------------
    # 両者が全コマを使い切っていれば引き分け
    # ----------------------------------------------

    if (
        p1_total == 6
        and p2_total == 6
    ):
        return (0, "both_out_of_pieces")

    # ----------------------------------------------
    # 手番判定
    #
    # 初期状態は先手。
    # 配置数が偶数なら先手、奇数なら後手。
    # ----------------------------------------------

    placed_count = p1_total + p2_total

    current_player = (
        PLAYER1 if placed_count % 2 == 0
        else PLAYER2
    )

    # ----------------------------------------------
    # 手番プレイヤーの合法手判定
    # ----------------------------------------------

    if not has_legal_move(
        current_player,
        a_info,
        b_info,
        c_info,
        empty_mask,
        medium_legal_mask,
        large_legal_mask
    ):
        return (
            3 - current_player,
            "no_legal_move"
        )

    return None


# --------------------------------------------------
# SQLite
# --------------------------------------------------

def init_db(conn):

    conn.execute("""
        CREATE TABLE IF NOT EXISTS terminals_checked (
            canonical INTEGER PRIMARY KEY,
            winner INTEGER NOT NULL,
            reason TEXT NOT NULL,
            placed_count INTEGER NOT NULL
        )
    """)

    conn.commit()


# --------------------------------------------------
# 全盤面走査
# --------------------------------------------------

def scan_slice(
    conn,
    a_start,
    a_end,
    state_limit,
    batch,
    progress_interval
):

    cur = conn.cursor()

    total = (
        (a_end - a_start)
        * state_limit
        * state_limit
    )

    scanned = 0
    terminal_count = 0
    invalid_count = 0

    reason_counts = {
        "three_in_a_row": 0,
        "both_out_of_pieces": 0,
        "no_legal_move": 0,
    }

    to_insert = []

    start_time = time.time()

    for a in range(a_start, a_end):

        a_info = _state_info[a]

        for b in range(state_limit):

            b_info = _state_info[b]

            for c in range(state_limit):

                c_info = _state_info[c]

                scanned += 1

                result = check_terminal(a, b, c)

                if result is not None:

                    winner, reason = result

                    if winner == "INVALID":
                        invalid_count += 1

                    else:

                        terminal_count += 1
                        reason_counts[reason] += 1

                        placed_count = (
                            a_info["n1"]
                            + a_info["n2"]
                            + b_info["n1"]
                            + b_info["n2"]
                            + c_info["n1"]
                            + c_info["n2"]
                        )

                        canon = canonical_index(a, b, c)

                        to_insert.append((
                            canon,
                            winner,
                            reason,
                            placed_count
                        ))

                # ----------------------------------
                # DBへの書き込み
                # ----------------------------------

                if len(to_insert) >= batch:

                    cur.executemany("""
                        INSERT OR IGNORE INTO terminals_checked
                        (canonical, winner, reason, placed_count)
                        VALUES (?, ?, ?, ?)
                    """, to_insert)

                    conn.commit()
                    to_insert.clear()

                # ----------------------------------
                # 進捗表示
                # ----------------------------------

                if scanned % progress_interval == 0:

                    elapsed = time.time() - start_time

                    print(
                        f"scanned={scanned:,}/{total:,}, "
                        f"terminals={terminal_count:,}, "
                        f"invalid={invalid_count:,}, "
                        f"elapsed={elapsed:.1f}s",
                        flush=True
                    )

    # 残りを書き込む
    if to_insert:

        cur.executemany("""
            INSERT OR IGNORE INTO terminals_checked
            (canonical, winner, reason, placed_count)
            VALUES (?, ?, ?, ?)
        """, to_insert)

        conn.commit()

    elapsed = time.time() - start_time

    print("\n探索範囲終了")
    print(f"走査盤面数       : {scanned:,}")
    print(f"終局盤面数       : {terminal_count:,}")
    print(f"不正盤面数       : {invalid_count:,}")

    print("\n終局理由別")
    for reason, count in reason_counts.items():
        print(f"{reason:24s}: {count:,}")

    print(f"\n経過時間         : {elapsed:.1f}秒")


# --------------------------------------------------
# メイン
# --------------------------------------------------

def main():

    parser = argparse.ArgumentParser(
        description="全盤面の終局状態を判定する"
    )

    parser.add_argument(
        "--db",
        required=True,
        help="SQLiteデータベース名"
    )

    parser.add_argument(
        "--a-start",
        type=int,
        default=0
    )

    parser.add_argument(
        "--a-end",
        type=int,
        default=None
    )

    parser.add_argument(
        "--state-limit",
        type=int,
        default=RADIX_FULL,
        help="各層で走査する状態数。テスト用"
    )

    parser.add_argument(
        "--batch",
        type=int,
        default=100000
    )

    parser.add_argument(
        "--progress-interval",
        type=int,
        default=1000000
    )

    parser.add_argument(
        "--reset",
        action="store_true",
        help="terminals_checkedテーブルを削除して再実行"
    )

    args = parser.parse_args()

    state_limit = args.state_limit

    if not 1 <= state_limit <= RADIX_FULL:
        parser.error("state-limitが不正です")

    a_end = (
        state_limit
        if args.a_end is None
        else args.a_end
    )

    if not (
        0 <= args.a_start < a_end <= state_limit
    ):
        parser.error("a-start / a-end の範囲が不正です")

    if args.batch <= 0 or args.progress_interval <= 0:
        parser.error("batchとprogress-intervalは正の整数にしてください")

    print("単一サイズ状態を生成しています...")
    build_single_size_states()

    print("状態情報を事前計算しています...")
    build_state_info()

    print("対称変換テーブルを生成しています...")
    build_transform_index()

    print(f"単一サイズ状態数: {RADIX_FULL}")
    print(
        "今回の走査盤面数: "
        f"{(a_end - args.a_start) * state_limit * state_limit:,}"
    )

    conn = sqlite3.connect(args.db, timeout=60)

    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")

    if args.reset:
        conn.execute("DROP TABLE IF EXISTS terminals_checked")
        conn.commit()

    init_db(conn)

    try:

        scan_slice(
            conn,
            args.a_start,
            a_end,
            state_limit,
            args.batch,
            args.progress_interval
        )

    finally:
        conn.close()


if __name__ == "__main__":
    main()
