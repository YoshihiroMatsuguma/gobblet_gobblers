#!/usr/bin/env python3
# check_one_ply_predecessors.py
#
# 終局DBの盤面から一手前の盤面を復元し、
# その親局面から元の終局盤面へ合法手で戻れるかを検証する。
#
# 盤面の層順:
#   [large, medium, small]
# 各マスの値:
#   0=空、1=先手、2=後手
#
# このプログラムは終局DBを読み取り専用で開く。
# retrograde解析用DBは作成・変更しない。

import argparse
import itertools
import sqlite3
import sys
import time
from collections import defaultdict

RADIX = 1423
BOARD_CELLS = 9
PIECES_PER_SIZE = 2

# 層の添字は [large, medium, small]
LARGE = 0
MEDIUM = 1
SMALL = 2

PLAYER1 = 1
PLAYER2 = 2

LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)

REASONS = ("line", "draw", "no_legal_move")


# ------------------------------------------------------------
# 1. 単一サイズの全状態とインデックス
# ------------------------------------------------------------

def build_single_size_states():
    """生成プログラムと同じ順序で1423個の層状態を作る。"""
    states = []
    cells = list(range(BOARD_CELLS))

    for p1_count in range(3):
        for p2_count in range(3):
            for p1_positions in itertools.combinations(cells, p1_count):
                remaining = [p for p in cells if p not in p1_positions]

                for p2_positions in itertools.combinations(
                    remaining, p2_count
                ):
                    layer = [0] * BOARD_CELLS

                    for pos in p1_positions:
                        layer[pos] = PLAYER1

                    for pos in p2_positions:
                        layer[pos] = PLAYER2

                    states.append(tuple(layer))

    if len(states) != RADIX:
        raise RuntimeError(
            f"層状態数が不正です: {len(states)} (expected={RADIX})"
        )

    state_to_index = {state: i for i, state in enumerate(states)}
    return states, state_to_index


def unpack_full_index(index):
    c = index % RADIX
    index //= RADIX
    b = index % RADIX
    a = index // RADIX
    return a, b, c


def pack_full_index(a, b, c):
    return (a * RADIX + b) * RADIX + c


# ------------------------------------------------------------
# 2. 盤面の対称変換とcanonical ID
# ------------------------------------------------------------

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
        rotations.append([rotate_once(p) for p in rotations[-1]])

    result = []
    seen = set()

    for rotation in rotations:
        for reflected in (False, True):
            perm = (
                [reflect_horizontal(p) for p in rotation]
                if reflected else rotation
            )
            key = tuple(perm)

            if key not in seen:
                seen.add(key)
                result.append(key)

    return tuple(result)


SYMMETRIES = generate_symmetries()


def canonical_index_from_board(board, state_to_index):
    """[large, medium, small]形式の盤面をcanonical IDにする。"""
    best = None

    for perm in SYMMETRIES:
        transformed_indices = []

        for layer in board:
            transformed = tuple(layer[perm[pos]] for pos in range(9))
            transformed_indices.append(state_to_index[transformed])

        value = pack_full_index(*transformed_indices)

        if best is None or value < best:
            best = value

    return best


def decode_board(canonical, states):
    a, b, c = unpack_full_index(canonical)
    return (states[a], states[b], states[c])


# ------------------------------------------------------------
# 3. 盤面・ルール判定
# ------------------------------------------------------------

def count_pieces(board, player):
    return sum(layer.count(player) for layer in board)


def placed_count(board):
    return count_pieces(board, PLAYER1) + count_pieces(board, PLAYER2)


def get_current_player(board):
    """初期局面を先手とし、配置数の偶奇で手番を求める。"""
    return PLAYER1 if placed_count(board) % 2 == 0 else PLAYER2


def get_top_view(board):
    """各マスの最上面のプレイヤーを返す。"""
    top = []

    for pos in range(9):
        player = 0

        for layer_idx in (LARGE, MEDIUM, SMALL):
            if board[layer_idx][pos] != 0:
                player = board[layer_idx][pos]
                break

        top.append(player)

    return tuple(top)


def get_top_size(board, pos):
    """
    最上面のサイズを返す。
    small=0, medium=1, large=2, 空マス=-1
    """
    if board[LARGE][pos] != 0:
        return 2
    if board[MEDIUM][pos] != 0:
        return 1
    if board[SMALL][pos] != 0:
        return 0
    return -1


def get_winners(board):
    top = get_top_view(board)
    winners = set()

    for i, j, k in LINES:
        player = top[i]

        if player != 0 and top[j] == player and top[k] == player:
            winners.add(player)

    return winners


def get_legal_moves(board, player):
    """
    合法手を (layer_idx, size, position) で返す。
    sizeはsmall=0, medium=1, large=2。
    layer_idxはlarge=0, medium=1, small=2。
    """
    moves = []

    # size=0 small, size=1 medium, size=2 large
    size_to_layer = {
        0: SMALL,
        1: MEDIUM,
        2: LARGE,
    }

    for size in (0, 1, 2):
        layer_idx = size_to_layer[size]

        if board[layer_idx].count(player) >= PIECES_PER_SIZE:
            continue

        for pos in range(9):
            if get_top_size(board, pos) < size:
                moves.append((layer_idx, size, pos))

    return moves


def terminal_result(board):
    """
    終局なら (winner, reason)、非終局ならNone。
    winner: 0=引き分け、1=先手、2=後手
    """
    winners = get_winners(board)

    if len(winners) > 1:
        return ("INVALID", "both_players_have_line")

    if len(winners) == 1:
        return (next(iter(winners)), "line")

    p1_remaining = 6 - count_pieces(board, PLAYER1)
    p2_remaining = 6 - count_pieces(board, PLAYER2)

    if p1_remaining == 0 and p2_remaining == 0:
        return (0, "draw")

    current = get_current_player(board)

    if not get_legal_moves(board, current):
        return (3 - current, "no_legal_move")

    return None


def board_to_text(board):
    """全層を表示。各マスは大・中・小の順。"""
    rows = []

    for row in range(3):
        cells = []

        for col in range(3):
            pos = row * 3 + col
            stack = []

            for layer_idx, layer_name in (
                (LARGE, "L"), (MEDIUM, "M"), (SMALL, "S")
            ):
                player = board[layer_idx][pos]

                if player == PLAYER1:
                    stack.append(f"1{layer_name}")
                elif player == PLAYER2:
                    stack.append(f"2{layer_name}")

            cells.append("/".join(stack) if stack else ".")

        rows.append(" | ".join(f"{cell:>8}" for cell in cells))

    return "\n".join(rows)


# ------------------------------------------------------------
# 4. 終局盤面から一手前を復元
# ------------------------------------------------------------

def get_last_mover(board):
    """
    終局盤面の配置数から最後に置いたプレイヤーを求める。
    P1=P2+1なら先手、P1=P2なら後手。
    """
    p1 = count_pieces(board, PLAYER1)
    p2 = count_pieces(board, PLAYER2)

    if p1 == p2 + 1:
        return PLAYER1

    if p1 == p2 and p2 > 0:
        return PLAYER2

    return None


def generate_one_ply_predecessors(
    terminal_board, terminal_canonical, states, state_to_index
):
    """
    終局盤面の最上面にある「最後に置いたプレイヤーのコマ」を
    1個取り除き、親局面候補を列挙する。

    候補は以下をすべて満たすものに限定:
      1. 配置数から最後の手番が一意に決まる
      2. 取り除くコマがそのプレイヤーのもの
      3. 取り除いた親局面が非終局
      4. 親局面の手番が最後に置いたプレイヤー
      5. 取り除いた位置・サイズへの配置が合法
      6. その一手を戻した盤面のcanonical IDが元盤面と一致
    """
    last_mover = get_last_mover(terminal_board)

    if last_mover is None:
        return [], "配置数の差が交互着手の条件を満たさない"

    predecessors = {}
    # 大→中→小の順で最上面のコマだけを候補にする。
    for layer_idx in (LARGE, MEDIUM, SMALL):
        for pos in range(9):
            player = terminal_board[layer_idx][pos]

            if player != last_mover:
                continue

            # より大きい層にコマがあれば、このコマは隠れている。
            if layer_idx > LARGE and terminal_board[LARGE][pos] != 0:
                continue
            if layer_idx > MEDIUM and terminal_board[MEDIUM][pos] != 0:
                continue

            parent_layers = [list(layer) for layer in terminal_board]
            parent_layers[layer_idx][pos] = 0
            parent = tuple(tuple(layer) for layer in parent_layers)

            # 取り除いた結果が正しい手番になるか。
            if get_current_player(parent) != last_mover:
                continue

            # 親局面が既に終局しているなら、そこから着手できない。
            if terminal_result(parent) is not None:
                continue

            # 取り除いたサイズのコマが親局面で合法に置けるか。
            layer_to_size = {
                LARGE: 2,
                MEDIUM: 1,
                SMALL: 0,
            }
            size = layer_to_size[layer_idx]

            legal = any(
                move_layer == layer_idx
                and move_size == size
                and move_pos == pos
                for move_layer, move_size, move_pos
                in get_legal_moves(parent, last_mover)
            )

            if not legal:
                continue

            # 親局面にコマを置き直す。
            child_layers = [list(layer) for layer in parent]
            child_layers[layer_idx][pos] = last_mover
            child = tuple(tuple(layer) for layer in child_layers)

            child_canonical = canonical_index_from_board(
                child, state_to_index
            )

            if child_canonical != terminal_canonical:
                continue

            parent_canonical = canonical_index_from_board(
                parent, state_to_index
            )

            predecessors[parent_canonical] = {
                "board": parent,
                "last_mover": last_mover,
                "layer_idx": layer_idx,
                "size": size,
                "position": pos,
            }

    return list(predecessors.values()), None


# ------------------------------------------------------------
# 5. DBから終局盤面を読み、検証
# ------------------------------------------------------------

def load_terminal_rows(db_path, table, reason, limit, offset):
    # URIのread-onlyモードで開き、DBを変更できないようにする。
    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)

    # テーブル名はSQL識別子なので、英数字と_だけ許可する。
    if not table.replace("_", "").isalnum():
        raise ValueError("テーブル名に使用できない文字が含まれています")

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

    try:
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()

    return rows


def verify_row(row, states, state_to_index):
    canonical, stored_winner, stored_reason, stored_placed = row
    board = decode_board(canonical, states)

    actual_placed = placed_count(board)
    actual_terminal = terminal_result(board)

    result = {
        "canonical": canonical,
        "stored_winner": stored_winner,
        "stored_reason": stored_reason,
        "stored_placed": stored_placed,
        "actual_placed": actual_placed,
        "actual_terminal": actual_terminal,
        "predecessors": [],
        "error": None,
    }

    if actual_placed != stored_placed:
        result["error"] = (
            f"placed_count不一致: DB={stored_placed}, actual={actual_placed}"
        )
        return result

    if actual_terminal is None:
        result["error"] = "DB上の終局盤面が、ルール上は非終局"
        return result

    if actual_terminal[0] == "INVALID":
        result["error"] = "両プレイヤーが同時に3個並べている"
        return result

    if actual_terminal != (stored_winner, stored_reason):
        result["error"] = (
            "終局情報不一致: "
            f"DB={(stored_winner, stored_reason)}, "
            f"盤面判定={actual_terminal}"
        )
        return result

    predecessors, reason = generate_one_ply_predecessors(
        board, canonical, states, state_to_index
    )

    result["predecessors"] = predecessors
    result["no_predecessor_reason"] = reason
    return result


def main():
    parser = argparse.ArgumentParser(
        description="終局盤面から一手前の局面を復元して検証する"
    )
    parser.add_argument(
        "--db", default="gobblet_term_filtered.db",
        help="終局DBのパス (default: gobblet_term_filtered.db)"
    )
    parser.add_argument(
        "--table", default="terminals_turn_valid",
        help="終局テーブル名 (default: terminals_turn_valid)"
    )
    parser.add_argument(
        "--reason", choices=(*REASONS, "all"), default="all",
        help="調べる終局理由 (default: all)"
    )
    parser.add_argument(
        "--limit", type=int, default=5,
        help="取得する終局盤面数 (default: 5)"
    )
    parser.add_argument(
        "--offset", type=int, default=0,
        help="取得開始位置 (default: 0)"
    )

    args = parser.parse_args()

    if args.limit <= 0 or args.offset < 0:
        parser.error("--limitは正数、--offsetは0以上にしてください")

    print("単一層状態を構築しています...")
    states, state_to_index = build_single_size_states()

    print(f"DB: {args.db}")
    print(f"Table: {args.table}")
    print(f"Reason: {args.reason}")
    print(f"Limit: {args.limit}, Offset: {args.offset}")

    try:
        rows = load_terminal_rows(
            args.db, args.table, args.reason, args.limit, args.offset
        )
    except sqlite3.Error as exc:
        print(f"DB読み込みエラー: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"引数エラー: {exc}", file=sys.stderr)
        return 2

    if not rows:
        print("該当する終局盤面がありません。")
        return 0

    counts = defaultdict(int)
    started = time.time()

    for number, row in enumerate(rows, 1):
        result = verify_row(row, states, state_to_index)

        print("\n" + "=" * 72)
        print(
            f"[{number}/{len(rows)}] canonical={result['canonical']}"
        )
        print(
            f"DB終局情報: winner={result['stored_winner']}, "
            f"reason={result['stored_reason']}, "
            f"placed={result['stored_placed']}"
        )

        board = decode_board(result["canonical"], states)
        print("終局盤面 [large / medium / small]:")
        print(board_to_text(board))

        if result["error"]:
            print(f"[ERROR] {result['error']}")
            counts["error"] += 1
            continue

        predecessors = result["predecessors"]

        if not predecessors:
            print("[NO PREDECESSOR] 条件を満たす一手前の盤面がありません。")
            print(
                "これは直ちに逆生成処理の誤りを意味しません。"
                "全組み合わせから作られた終局盤面には、"
                "実際の対局手順では到達できない盤面も含まれ得ます。"
            )
            counts["no_predecessor"] += 1
            continue

        print(f"[OK] 一手前の盤面候補: {len(predecessors)}")

        for pred_no, pred in enumerate(predecessors, 1):
            layer_name = {
                LARGE: "大",
                MEDIUM: "中",
                SMALL: "小",
            }[pred["layer_idx"]]

            print(
                f"\n  親局面候補 {pred_no}: "
                f"最後の着手=P{pred['last_mover']}、"
                f"{layer_name}コマ、位置={pred['position']}"
            )
            print(board_to_text(pred["board"]))
            counts["predecessor"] += 1

        counts["verified_terminal"] += 1

    elapsed = time.time() - started

    print("\n" + "=" * 72)
    print("検証結果")
    print(f"読み込んだ終局盤面: {len(rows)}")
    print(f"DB/終局判定エラー: {counts['error']}")
    print(f"一手前候補あり: {counts['verified_terminal']}")
    print(f"一手前候補なし: {counts['no_predecessor']}")
    print(f"復元した親局面候補総数: {counts['predecessor']}")
    print(f"経過時間: {elapsed:.2f}秒")
    print("\n※終局DBは読み取り専用で開いています。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
