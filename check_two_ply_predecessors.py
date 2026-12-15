
#!/usr/bin/env python3
# check_two_ply_predecessors.py
#
# 終局盤面から一手前、二手前の盤面を再帰的に復元する。
# 各段階で盤面を正規化し、正規化後の盤面を表示する。
#
# 必要ファイル:
#   check_one_ply_predecessors.py
#
# 終局DBは読み取り専用で開く。

import argparse
import sqlite3

import check_one_ply_predecessors as core


# ------------------------------------------------------------
# 1. 正規化に使用する8種類の対称変換
# ------------------------------------------------------------

def generate_named_symmetries():

    def rotate_once(pos):
        row, col = divmod(pos, 3)
        return col * 3 + (2 - row)

    def reflect_horizontal(pos):
        row, col = divmod(pos, 3)
        return row * 3 + (2 - col)

    identity = list(range(9))
    rotations = [identity]

    for _ in range(3):
        rotations.append(
            [rotate_once(p) for p in rotations[-1]]
        )

    result = []

    for i, rotation in enumerate(rotations):

        degrees = i * 90

        result.append((
            f"回転{degrees}度",
            tuple(rotation)
        ))

        reflected = [
            reflect_horizontal(p)
            for p in rotation
        ]

        result.append((
            f"回転{degrees}度後に左右反転",
            tuple(reflected)
        ))

    return result


SYMMETRIES = generate_named_symmetries()


# ------------------------------------------------------------
# 2. 盤面を正規化
# ------------------------------------------------------------

def normalize_board(board, state_to_index):

    best_id = None
    best_board = None
    best_name = None

    for name, perm in SYMMETRIES:

        transformed_layers = []

        for layer in board:

            transformed = tuple(
                layer[perm[pos]]
                for pos in range(9)
            )

            transformed_layers.append(transformed)

        transformed_layers = tuple(transformed_layers)

        indices = [
            state_to_index[layer]
            for layer in transformed_layers
        ]

        canonical = core.pack_full_index(*indices)

        if best_id is None or canonical < best_id:

            best_id = canonical
            best_board = transformed_layers
            best_name = name

    return best_id, best_board, best_name


# ------------------------------------------------------------
# 3. 盤面表示
#    show_terminal_boards.py の表示形式を使用
#
#    1 = R
#    2 = B
#
#    層順: large, medium, small
# ------------------------------------------------------------

def layers_to_str(layers):

    cell_strs = []

    for pos in range(9):

        stack = []

        for layer_idx, layer in enumerate(layers):

            value = layer[pos]

            if value == 1:
                stack.append(f"R{layer_idx}")

            elif value == 2:
                stack.append(f"B{layer_idx}")

        cell_strs.append(
            "/".join(stack) if stack else "."
        )

    width = max(len(s) for s in cell_strs)

    lines = []

    for row in range(3):

        line = " ".join(
            f"{cell_strs[row * 3 + col]:>{width}}"
            for col in range(3)
        )

        lines.append(line)

    return "\n".join(lines)


def layers_to_top_str(layers):

    cell_strs = []

    for pos in range(9):

        cell = "."

        for layer_idx, layer in enumerate(layers):

            value = layer[pos]

            if value == 1:
                cell = f"R{layer_idx}"
                break

            elif value == 2:
                cell = f"B{layer_idx}"
                break

        cell_strs.append(cell)

    width = max(len(s) for s in cell_strs)

    lines = []

    for row in range(3):

        line = " ".join(
            f"{cell_strs[row * 3 + col]:>{width}}"
            for col in range(3)
        )

        lines.append(line)

    return "\n".join(lines)


def print_board(board):

    print("全コマ表示:")
    print(layers_to_str(board))

    print("\nトップビュー:")
    print(layers_to_top_str(board))


# ------------------------------------------------------------
# 4. 一手前の盤面を取得
# ------------------------------------------------------------

def get_normalized_predecessors(
    board,
    canonical,
    states,
    state_to_index
):

    predecessors, error = core.generate_one_ply_predecessors(
        board,
        canonical,
        states,
        state_to_index
    )

    results = {}

    for pred in predecessors:

        # 一手前の盤面を正規化
        parent_id, parent_board, transform = normalize_board(
            pred["board"],
            state_to_index
        )

        # 同一の正規化盤面は1つにまとめる
        if parent_id in results:
            continue

        results[parent_id] = {
            "canonical": parent_id,
            "board": parent_board,
            "transform": transform,
            "last_mover": pred["last_mover"],
            "layer_idx": pred["layer_idx"],
            "position": pred["position"],
        }

    return list(results.values()), error


# ------------------------------------------------------------
# 5. 再帰的に後退解析
# ------------------------------------------------------------

def trace_back(
    board,
    canonical,
    depth,
    states,
    state_to_index,
    max_branches,
    indent=""
):

    if depth <= 0:
        return

    predecessors, error = get_normalized_predecessors(
        board,
        canonical,
        states,
        state_to_index
    )

    print(
        f"{indent}一手戻した盤面候補: "
        f"{len(predecessors)}個"
    )

    if not predecessors:

        print(f"{indent}これ以上戻せる盤面はありません。")

        if error:
            print(f"{indent}理由: {error}")

        return

    # 表示数を制限
    shown = predecessors

    if max_branches > 0:
        shown = predecessors[:max_branches]

    if len(shown) < len(predecessors):

        print(
            f"{indent}※表示を先頭{len(shown)}個に制限"
            f"（候補総数={len(predecessors)}）"
        )

    for i, pred in enumerate(shown, 1):

        print()
        print(
            f"{indent}----- {depth}手戻し "
            f"候補 {i} -----"
        )

        print(f"{indent}Canonical ID: {pred['canonical']}")
        print(f"{indent}正規化変換: {pred['transform']}")

        print_board(pred["board"])

        # さらに一手戻す
        if depth > 1:

            print(
                f"\n{indent}この盤面からさらに一手戻す:"
            )

            trace_back(
                pred["board"],
                pred["canonical"],
                depth - 1,
                states,
                state_to_index,
                max_branches,
                indent + "    "
            )


# ------------------------------------------------------------
# 6. DBから終局盤面を取得
# ------------------------------------------------------------

def load_terminal_rows(
    db_path,
    table,
    reason,
    limit,
    offset
):

    if not table.replace("_", "").isalnum():
        raise ValueError("不正なテーブル名です")

    uri = f"file:{db_path}?mode=ro"

    conn = sqlite3.connect(uri, uri=True)

    try:

        query = (
            f"SELECT canonical, winner, reason, placed_count "
            f"FROM {table} "
        )

        params = []

        if reason != "all":
            query += "WHERE reason = ? "
            params.append(reason)

        query += "ORDER BY canonical LIMIT ? OFFSET ?"

        params.extend((limit, offset))

        return conn.execute(query, params).fetchall()

    finally:
        conn.close()


# ------------------------------------------------------------
# 7. メイン処理
# ------------------------------------------------------------

def main():

    parser = argparse.ArgumentParser(
        description="終局盤面から二手前まで後退解析する"
    )

    parser.add_argument(
        "--db",
        default="gobblet_term_filtered.db"
    )

    parser.add_argument(
        "--table",
        default="terminals_turn_valid"
    )

    parser.add_argument(
        "--reason",
        choices=("line", "draw", "no_legal_move", "all"),
        default="all"
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=3,
        help="調べる終局盤面の数"
    )

    parser.add_argument(
        "--offset",
        type=int,
        default=0
    )

    parser.add_argument(
        "--max-branches",
        type=int,
        default=5,
        help="各盤面から表示する候補数。0なら無制限"
    )

    args = parser.parse_args()

    if args.limit <= 0:
        parser.error("--limitは1以上にしてください")

    if args.offset < 0:
        parser.error("--offsetは0以上にしてください")

    if args.max_branches < 0:
        parser.error("--max-branchesは0以上にしてください")

    print("単一層状態を構築しています...")

    states, state_to_index = core.build_single_size_states()

    print(f"DB: {args.db}")
    print(f"Table: {args.table}")
    print(f"Reason: {args.reason}")
    print(f"Limit: {args.limit}")
    print()

    try:

        rows = load_terminal_rows(
            args.db,
            args.table,
            args.reason,
            args.limit,
            args.offset
        )

    except sqlite3.Error as exc:

        print(f"DB読み込みエラー: {exc}")
        return

    except ValueError as exc:

        print(f"引数エラー: {exc}")
        return

    if not rows:

        print("該当する終局盤面がありません。")
        return

    for number, row in enumerate(rows, 1):

        canonical, winner, reason, placed = row

        print("\n" + "=" * 70)
        print(f"終局盤面 {number}/{len(rows)}")
        print("=" * 70)

        # DB内のcanonical IDは既に正規化済み
        board = core.decode_board(canonical, states)

        print(f"Canonical ID: {canonical}")
        print(f"Winner: {winner}")
        print(f"Reason: {reason}")
        print(f"Placed count: {placed}")

        print("\n【終局盤面】")
        print("正規化状態: DB登録済みcanonical盤面")
        print_board(board)

        # DB情報と盤面の終局判定を照合
        actual = core.terminal_result(board)

        if actual != (winner, reason):

            print("\n[ERROR] DBの終局情報と盤面判定が一致しません")
            print(f"DB: {(winner, reason)}")
            print(f"盤面判定: {actual}")
            continue

        print("\n【後退解析開始】")

        trace_back(
            board,
            canonical,
            2,
            states,
            state_to_index,
            args.max_branches
        )

    print("\n処理終了")
    print("※終局DBは読み取り専用で開いています。")


if __name__ == "__main__":
    main()
