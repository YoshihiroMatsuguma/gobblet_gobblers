
import argparse
import sqlite3
import itertools
import sys
import time

RADIX_FULL = 1423
FULL_MASK = (1 << 9) - 1

LINES = [
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6)
]

LINE_MASKS = [
    sum(1 << p for p in line)
    for line in LINES
]

_single_size_states = []
_single_state_to_index = {}
_state_info = []


# --------------------------------------------------
# 1. 1種類のサイズのコマの配置状態を生成
# --------------------------------------------------

def build_single_size_states():
    global _single_size_states
    global _single_state_to_index
    global _state_info

    states = []
    cells = list(range(9))

    for k in range(3):
        for l in range(3):
            for pos1 in itertools.combinations(cells, k):
                remaining = [p for p in cells if p not in pos1]

                for pos2 in itertools.combinations(remaining, l):
                    arr = [0] * 9

                    for p in pos1:
                        arr[p] = 1

                    for p in pos2:
                        arr[p] = 2

                    states.append(tuple(arr))

    _single_size_states = states
    _single_state_to_index = {
        state: i for i, state in enumerate(states)
    }

    # 各状態の占有マス、プレイヤー別の配置マス、
    # プレイヤー別のコマ数を事前計算
    _state_info = []

    for state in states:
        p1_mask = 0
        p2_mask = 0

        for i, v in enumerate(state):
            if v == 1:
                p1_mask |= 1 << i
            elif v == 2:
                p2_mask |= 1 << i

        _state_info.append({
            "p1": p1_mask,
            "p2": p2_mask,
            "occupied": p1_mask | p2_mask,
            "p1_count": state.count(1),
            "p2_count": state.count(2),
        })

    print(f"Single-size states: {len(states)}")


# --------------------------------------------------
# 2. 盤面インデックス
# --------------------------------------------------

def pack_full_index(a, b, c):
    return (a * RADIX_FULL + b) * RADIX_FULL + c


def unpack_full_index(idx):
    c = idx % RADIX_FULL
    idx //= RADIX_FULL

    b = idx % RADIX_FULL
    a = idx // RADIX_FULL

    return a, b, c


# --------------------------------------------------
# 盤面の文字列化・表示
# --------------------------------------------------

def layers_to_str(layers, player_chars=(". ", "B", "R")):
    """
    layers:
        [layer_a, layer_b, layer_c]
        a = 大コマ
        b = 中コマ
        c = 小コマ

    各マスについて、存在するコマを
    プレイヤー記号 + 層番号 で表示する。

    例:
        B0/R1
        R0
        .
    """

    cell_strs = []

    for pos in range(9):
        stack = []

        # a -> b -> c の順に調べる
        for layer_idx, layer in enumerate(layers):
            v = layer[pos]

            if v != 0:
                p_ch = (
                    player_chars[v]
                    if v < len(player_chars)
                    else str(v)
                )

                stack.append(f"{p_ch}{layer_idx}")

        cell_strs.append("/".join(stack) if stack else ".")

    # セルの幅を統一
    width = max(len(s) for s in cell_strs)

    lines = []

    for r in range(3):
        row = " ".join(
            f"{cell_strs[r * 3 + c]:>{width}}"
            for c in range(3)
        )

        lines.append(row)

    return "\n".join(lines)


def abc_to_str(a, b, c):
    """
    a, b, c のインデックスから盤面文字列を生成する。
    """

    layers = [
        _single_size_states[a],
        _single_size_states[b],
        _single_size_states[c]
    ]

    return layers_to_str(layers)


def canon_to_str(canon):
    """
    canonical盤面IDから盤面文字列を生成する。
    """

    a, b, c = unpack_full_index(canon)

    return abc_to_str(a, b, c)


def print_board(a, b, c):
    """
    盤面をコンソールに表示する。
    """

    print(abc_to_str(a, b, c))


# --------------------------------------------------
# 3. 対称変換
# --------------------------------------------------

def gen_symmetries():
    perms = []

    def rotate_once(p):
        r = p // 3
        c = p % 3
        return c * 3 + (2 - r)

    rot1 = [rotate_once(i) for i in range(9)]
    rot2 = [rotate_once(i) for i in rot1]
    rot3 = [rotate_once(i) for i in rot2]

    rotations = [
        list(range(9)),
        rot1,
        rot2,
        rot3
    ]

    def reflect_h(p):
        r = p // 3
        c = p % 3
        return r * 3 + (2 - c)

    for rotation in rotations:
        perms.append(rotation)
        perms.append([reflect_h(x) for x in rotation])

    unique = []
    seen = set()

    for perm in perms:
        key = tuple(perm)

        if key not in seen:
            seen.add(key)
            unique.append(perm)

    return unique


SYMM = gen_symmetries()


def permute_single_state(state, perm):
    return tuple(state[perm[i]] for i in range(9))


def canonical_index(idx):
    a, b, c = unpack_full_index(idx)

    best = None

    for perm in SYMM:
        a2 = _single_state_to_index[
            permute_single_state(_single_size_states[a], perm)
        ]

        b2 = _single_state_to_index[
            permute_single_state(_single_size_states[b], perm)
        ]

        c2 = _single_state_to_index[
            permute_single_state(_single_size_states[c], perm)
        ]

        value = pack_full_index(a2, b2, c2)

        if best is None or value < best:
            best = value

    return best


# --------------------------------------------------
# 4. 勝利判定
# --------------------------------------------------

def has_three_in_a_row(mask):
    for line in LINE_MASKS:
        if (mask & line) == line:
            return True

    return False


# --------------------------------------------------
# 5. 合法手の有無を判定
# --------------------------------------------------

def has_legal_move(player, a_info, b_info, c_info):

    # 各サイズの残りのコマ数を確認
    if player == 1:
        large_count = a_info["p1_count"]
        medium_count = b_info["p1_count"]
        small_count = c_info["p1_count"]
    else:
        large_count = a_info["p2_count"]
        medium_count = b_info["p2_count"]
        small_count = c_info["p2_count"]

    a_occ = a_info["occupied"]
    b_occ = b_info["occupied"]
    c_occ = c_info["occupied"]

    # 大コマ：大コマが置かれていないマスなら置ける
    if large_count < 2:
        if (FULL_MASK & ~a_occ) != 0:
            return True

    # 中コマ：大コマ・中コマが置かれていないマスなら置ける
    if medium_count < 2:
        if (FULL_MASK & ~(a_occ | b_occ)) != 0:
            return True

    # 小コマ：何も置かれていないマスにのみ置ける
    if small_count < 2:
        if (FULL_MASK & ~(a_occ | b_occ | c_occ)) != 0:
            return True

    return False


# --------------------------------------------------
# 6. 盤面の終局判定
# --------------------------------------------------

def check_terminal(a_info, b_info, c_info):

    p1_count = (
        a_info["p1_count"]
        + b_info["p1_count"]
        + c_info["p1_count"]
    )

    p2_count = (
        a_info["p2_count"]
        + b_info["p2_count"]
        + c_info["p2_count"]
    )

    # ----------------------------------------------
    # コマ数による事前判定
    # ----------------------------------------------

    if p1_count != p2_count and p1_count != p2_count + 1:
        return None

    # ----------------------------------------------
    # 盤面の最上段に見えているコマを取得
    # a = 大コマ
    # b = 中コマ
    # c = 小コマ
    # ----------------------------------------------

    a_occ = a_info["occupied"]
    b_occ = b_info["occupied"]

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

    p1_win = has_three_in_a_row(p1_top)
    p2_win = has_three_in_a_row(p2_top)

    # 両者同時の勝利は除外
    if p1_win and p2_win:
        return None

    # 先手の勝利
    if p1_win:
        return (1, "line", p1_count + p2_count)

    # 後手の勝利
    if p2_win:
        return (2, "line", p1_count + p2_count)

    # ----------------------------------------------
    # 両者がすべてのコマを配置済みなら引き分け
    # ----------------------------------------------

    if p1_count == 6 and p2_count == 6:
        return (0, "draw", 12)

    # ----------------------------------------------
    # 手番の判定
    # ----------------------------------------------

    if p1_count == p2_count:
        current_player = 1
    else:
        current_player = 2

    # ----------------------------------------------
    # 合法手が存在しなければ手番側の負け
    # ----------------------------------------------

    if not has_legal_move(
        current_player,
        a_info,
        b_info,
        c_info
    ):
        winner = 2 if current_player == 1 else 1

        return (
            winner,
            "no_legal_move",
            p1_count + p2_count
        )

    return None


# --------------------------------------------------
# 7. データベース
# --------------------------------------------------

TABLE_NAME = "terminals_turn_valid"


def init_db(conn, reset=False):
    cur = conn.cursor()

    if reset:
        cur.execute(f"DROP TABLE IF EXISTS {TABLE_NAME}")

    cur.execute(f"""
        CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
            canonical INTEGER PRIMARY KEY,
            winner INTEGER NOT NULL,
            reason TEXT NOT NULL,
            placed_count INTEGER NOT NULL
        )
    """)

    conn.commit()


# --------------------------------------------------
# 8. 全盤面の走査
# --------------------------------------------------

def scan_slice(
    conn,
    a_start,
    a_end,
    scan_limit,
    batch,
    progress_interval
):
    cur = conn.cursor()

    t0 = time.time()

    total = (
        (a_end - a_start)
        * scan_limit
        * scan_limit
    )

    scanned = 0
    count_valid = 0
    count_invalid = 0
    count_terminal = 0

    to_insert = []

    for a in range(a_start, a_end):

        a_info = _state_info[a]

        for b in range(scan_limit):

            b_info = _state_info[b]

            # a,bの時点でコマ数を計算
            partial_p1 = (
                a_info["p1_count"]
                + b_info["p1_count"]
            )

            partial_p2 = (
                a_info["p2_count"]
                + b_info["p2_count"]
            )

            for c in range(scan_limit):

                scanned += 1

                c_info = _state_info[c]

                p1_count = partial_p1 + c_info["p1_count"]
                p2_count = partial_p2 + c_info["p2_count"]

                # ----------------------------------
                # 最初にコマ数による除外を実行
                # ----------------------------------

                if (
                    p1_count != p2_count
                    and p1_count != p2_count + 1
                ):
                    count_invalid += 1
                    continue

                count_valid += 1

                # ----------------------------------
                # 終局判定
                # ----------------------------------

                result = check_terminal(
                    a_info,
                    b_info,
                    c_info
                )

                if result is not None:

                    winner, reason, placed_count = result

                    idx = pack_full_index(a, b, c)
                    canon = canonical_index(idx)

                    to_insert.append((
                        canon,
                        winner,
                        reason,
                        placed_count
                    ))

                    count_terminal += 1

                # ----------------------------------
                # データベースへの一括登録
                # ----------------------------------

                if len(to_insert) >= batch:

                    cur.executemany(
                        f"""
                        INSERT OR IGNORE INTO {TABLE_NAME}
                        (canonical, winner, reason, placed_count)
                        VALUES (?, ?, ?, ?)
                        """,
                        to_insert
                    )

                    conn.commit()
                    to_insert.clear()

                # ----------------------------------
                # 進捗表示
                # ----------------------------------

                if scanned % progress_interval == 0:
                    elapsed = time.time() - t0

                    print(
                        f"scanned {scanned:,}/{total:,} "
                        f"({scanned / total * 100:.2f}%), "
                        f"valid={count_valid:,}, "
                        f"terminal={count_terminal:,}, "
                        f"elapsed={elapsed:.1f}s"
                    )

    # 残りを登録
    if to_insert:
        cur.executemany(
            f"""
            INSERT OR IGNORE INTO {TABLE_NAME}
            (canonical, winner, reason, placed_count)
            VALUES (?, ?, ?, ?)
            """,
            to_insert
        )

        conn.commit()

    elapsed = time.time() - t0

    print()
    print(f"Slice [{a_start}, {a_end}) finished")
    print(f"Scanned:          {scanned:,}")
    print(f"Count valid:      {count_valid:,}")
    print(f"Count invalid:    {count_invalid:,}")
    print(f"Terminal found:   {count_terminal:,}")
    print(f"Elapsed:          {elapsed:.1f}s")

def show_terminal_summary(conn):
    cur = conn.cursor()

    print()
    print("========== Terminal Summary ==========")

    # 終局理由ごとの件数
    cur.execute(f"""
        SELECT reason, COUNT(*)
        FROM {TABLE_NAME}
        GROUP BY reason
        ORDER BY reason
    """)

    reason_rows = cur.fetchall()

    print("\n[Reason]")
    reason_names = {
        "line": "3個並び",
        "draw": "全コマ配置による引き分け",
        "no_legal_move": "合法手なし"
    }

    for reason, count in reason_rows:
        name = reason_names.get(reason, reason)
        print(f"{name}: {count:,}")

    # 勝敗ごとの件数
    cur.execute(f"""
        SELECT winner, COUNT(*)
        FROM {TABLE_NAME}
        GROUP BY winner
        ORDER BY winner
    """)

    winner_rows = cur.fetchall()

    print("\n[Winner]")
    winner_names = {
        0: "引き分け",
        1: "先手勝利",
        2: "後手勝利"
    }

    for winner, count in winner_rows:
        name = winner_names.get(winner, str(winner))
        print(f"{name}: {count:,}")

    # 終局理由と勝敗の組み合わせ
    cur.execute(f"""
        SELECT reason, winner, COUNT(*)
        FROM {TABLE_NAME}
        GROUP BY reason, winner
        ORDER BY reason, winner
    """)

    detail_rows = cur.fetchall()

    print("\n[Reason x Winner]")
    print(f"{'終局理由':<25} {'勝敗':<15} {'件数':>12}")
    print("-" * 55)

    for reason, winner, count in detail_rows:
        reason_name = reason_names.get(reason, reason)
        winner_name = winner_names.get(winner, str(winner))

        print(
            f"{reason_name:<25} "
            f"{winner_name:<15} "
            f"{count:>12,}"
        )

    # 総登録数
    cur.execute(f"""
        SELECT COUNT(*)
        FROM {TABLE_NAME}
    """)

    total = cur.fetchone()[0]

    print("-" * 55)
    print(f"総登録数: {total:,}")
    print("======================================")

# --------------------------------------------------
# 9. メイン処理
# --------------------------------------------------

def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--db", required=True)

    parser.add_argument(
        "--a-start",
        type=int,
        default=0
    )

    parser.add_argument(
        "--a-end",
        type=int,
        default=RADIX_FULL
    )

    parser.add_argument(
        "--batch",
        type=int,
        default=50000
    )

    parser.add_argument(
        "--progress-interval",
        type=int,
        default=1000000
    )

    parser.add_argument(
        "--test-small",
        action="store_true"
    )

    parser.add_argument(
        "--reset",
        action="store_true"
    )

    args = parser.parse_args()

    # テスト時は走査範囲だけを50にする。
    # 対称変換用の状態は1423個すべて保持する。
    scan_limit = 50 if args.test_small else RADIX_FULL

    # テスト時に終了位置が初期値のままなら50に変更
    a_start = args.a_start
    a_end = args.a_end
    
    if args.test_small and a_end == RADIX_FULL:
        a_end = 50
    
    if (
        a_start < 0
        or a_end > scan_limit
        or a_start >= a_end
    ):
        print("Invalid range for a-start/a-end")
        sys.exit(1)

    if args.progress_interval <= 0:
        print("progress-interval must be positive")
        sys.exit(1)

    print("Building single-size states...")
    build_single_size_states()

    print(f"Scan limit: {scan_limit}")
    print(f"Scan range: [{args.a_start}, {args.a_end})")

    conn = sqlite3.connect(args.db, timeout=60)

    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")

    init_db(conn, args.reset)

    scan_slice(
        conn,
        a_start,
        a_end,
        scan_limit,
        args.batch,
        args.progress_interval
    )

    show_terminal_summary(conn)

    conn.close()


if __name__ == "__main__":
    main()
