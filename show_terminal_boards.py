
import argparse
import itertools
import sqlite3


# ==========================================
# 基本設定
# ==========================================

RADIX_FULL = 1423

TABLE_NAME = "terminals_turn_valid"

REASON_NAMES = {
    "line": "3個並び",
    "draw": "全コマ配置による引き分け",
    "no_legal_move": "合法手なし"
}

WINNER_NAMES = {
    0: "引き分け",
    1: "先手勝利",
    2: "後手勝利"
}


# ==========================================
# 1. 1種類のサイズのコマの配置状態を生成
# ==========================================

def build_single_size_states():

    states = []
    cells = list(range(9))

    for k in range(3):
        for l in range(3):

            for pos1 in itertools.combinations(cells, k):

                remaining = [
                    p for p in cells
                    if p not in pos1
                ]

                for pos2 in itertools.combinations(remaining, l):

                    arr = [0] * 9

                    for p in pos1:
                        arr[p] = 1

                    for p in pos2:
                        arr[p] = 2

                    states.append(tuple(arr))

    print(f"Single-size states: {len(states)}")

    return states


# ==========================================
# 2. canonical IDを各層のインデックスに分解
# ==========================================

def unpack_full_index(idx):

    c = idx % RADIX_FULL
    idx //= RADIX_FULL

    b = idx % RADIX_FULL
    a = idx // RADIX_FULL

    return a, b, c


# ==========================================
# 3. 各層の情報を盤面文字列に変換
# ==========================================

def layers_to_str(layers):

    cell_strs = []

    for pos in range(9):

        stack = []

        for layer_idx, layer in enumerate(layers):

            v = layer[pos]

            if v == 1:
                p_ch = "R"
                stack.append(f"{p_ch}{layer_idx}")

            elif v == 2:
                p_ch = "B"
                stack.append(f"{p_ch}{layer_idx}")

        cell_strs.append(
            "/".join(stack) if stack else "."
        )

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

def layers_to_top_str(layers):

    cell_strs = []

    for pos in range(9):

        cell = "."

        # 大・中・小の順に調べる
        for layer_idx, layer in enumerate(layers):

            v = layer[pos]

            if v == 1:
                cell = f"R{layer_idx}"
                break

            elif v == 2:
                cell = f"B{layer_idx}"
                break

        cell_strs.append(cell)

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


# ==========================================
# 4. 各層のインデックスから盤面文字列を生成
# ==========================================

def abc_to_str(a, b, c, states):

    layers = [
        states[a],
        states[b],
        states[c]
    ]

    return layers_to_str(layers)


# ==========================================
# 5. canonical IDから盤面文字列を生成
# ==========================================

def canon_to_str(canon, states):

    a, b, c = unpack_full_index(canon)

    return abc_to_str(a, b, c, states)


# ==========================================
# 6. 盤面を表示
# ==========================================

def print_board(canon, states):

    print(canon_to_str(canon, states))

# ==========================================
# 追加. 一番上の盤面のみを表示
# ==========================================

def abc_to_top_str(a, b, c, states):

    layers = [
        states[a],
        states[b],
        states[c]
    ]

    return layers_to_top_str(layers)


def canon_to_top_str(canon, states):

    a, b, c = unpack_full_index(canon)

    return abc_to_top_str(a, b, c, states)


def print_top_board(canon, states):

    print(canon_to_top_str(canon, states))


# ==========================================
# 7. DBから終局盤面を取得して表示
# ==========================================

def show_terminal_boards(conn, states, per_reason):

    cur = conn.cursor()

    cur.execute(f"""
        SELECT reason, COUNT(*)
        FROM {TABLE_NAME}
        GROUP BY reason
        ORDER BY reason
    """)

    reason_rows = cur.fetchall()

    print("\n========== 終局盤面の登録件数 ==========")

    for reason, count in reason_rows:

        name = REASON_NAMES.get(reason, reason)

        print(f"{name}: {count:,}")

    print("========================================")

    # 終局理由ごとに盤面を取得
    for reason, total in reason_rows:

        reason_name = REASON_NAMES.get(reason, reason)

        print("\n")
        print("=" * 60)
        print(f"終局理由: {reason_name}")
        print(f"DB登録件数: {total:,}")
        print(f"表示件数: {min(per_reason, total):,}")
        print("=" * 60)

        cur.execute(f"""
            SELECT canonical, winner, placed_count
            FROM {TABLE_NAME}
            WHERE reason = ?
            ORDER BY canonical
            LIMIT ?
        """, (reason, per_reason))

        rows = cur.fetchall()

        for i, (canonical, winner, placed_count) in enumerate(rows, 1):

            print()
            print(f"---------- {reason_name} #{i} ----------")

            print(f"Canonical ID : {canonical}")
            print(
                f"Winner       : "
                f"{WINNER_NAMES.get(winner, winner)}"
            )
            print(f"Reason       : {reason_name}")
            print(f"Placed count : {placed_count}")

            print("\n全コマ表示:")
            print_board(canonical, states)

            print("\nトップビュー:")
            print_top_board(canonical, states)

            print("-" * 40)


# ==========================================
# 8. メイン処理
# ==========================================

def main():

    parser = argparse.ArgumentParser(
        description="DB内の終局盤面を表示する"
    )

    parser.add_argument(
        "--db",
        required=True,
        help="終局盤面DBのファイル名"
    )

    parser.add_argument(
        "--per-reason",
        type=int,
        default=3,
        help="終局理由ごとの表示件数"
    )

    args = parser.parse_args()

    if args.per_reason <= 0:
        parser.error("per-reasonは1以上にしてください")

    # 配置状態を生成
    states = build_single_size_states()

    if len(states) != RADIX_FULL:
        raise RuntimeError(
            f"状態数が一致しません: {len(states)}"
        )

    # DBに接続
    conn = sqlite3.connect(args.db)

    try:

        # テーブルの存在確認
        cur = conn.cursor()

        cur.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name=?
        """, (TABLE_NAME,))

        if cur.fetchone() is None:
            raise RuntimeError(
                f"テーブル {TABLE_NAME} が見つかりません"
            )

        # 終局盤面を表示
        show_terminal_boards(
            conn,
            states,
            args.per_reason
        )

    finally:
        conn.close()


if __name__ == "__main__":
    main()
