import argparse
import sqlite3
from pathlib import Path
import check_one_ply_predecessors as core
import check_two_ply_predecessors as two

LABEL = {0:'引き分け', 1:'先手必勝', 2:'後手必勝', None:'未確定'}
SIZES = ('大','中','小')

def manual_board():
    print('大・中・小の順に各層を入力。0=空き、1=先手、2=後手')
    print('例: 010000000 （上段中央に先手のコマ）')
    board=[]
    for size in SIZES:
        s=input(f'{size}コマの層: ').strip().replace(' ','')
        if len(s)!=9 or any(c not in '012' for c in s):
            raise ValueError('各層は0～2の数字9個で入力してください')
        layer=tuple(map(int,s))
        if any(layer.count(p)>2 for p in (1,2)):
            raise ValueError('同じ大きさのコマは各プレイヤー2個までです')
        board.append(layer)
    return tuple(board)

def main():
    p=argparse.ArgumentParser(description='任意盤面の合法手と解析結果を表示')
    p.add_argument('--db',default='gobblet_retrograde_transitions_full.db')
    g=p.add_mutually_exclusive_group()
    g.add_argument('--id',type=int)
    g.add_argument('--manual',action='store_true')
    a=p.parse_args()
    path=Path(a.db).resolve()
    if not path.is_file(): p.error(f'DBがありません: {path}')
    states,index=core.build_single_size_states()
    if a.id is not None and not 0<=a.id<len(states)**3: p.error('IDが範囲外です')
    try:
        board=manual_board() if a.manual else core.decode_board(a.id,states) if a.id is not None else tuple((0,)*9 for _ in range(3))
    except ValueError as e: p.error(str(e))
    history=[]
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
        meta=dict(db.execute('SELECT key,value FROM metadata'))
        print('解析モード:',meta.get('mode'),'状態:',meta.get('status'))
        if (meta.get('mode'),meta.get('status'))!=('full','complete'):
            print('注意: 全解析済みDBではありません。')
        def lookup(b):
            cid=two.normalize_board(b,index)[0]
            row=db.execute('SELECT winner,dtm,placed_count,player,reason FROM states WHERE canonical=?',(cid,)).fetchone()
            if row is None: return cid,None,None,False
            w,d,n,player,reason=row
            if n!=core.placed_count(b) or player!=core.get_current_player(b):
                raise RuntimeError(f'DBの配置数または手番が不一致: {cid}')
            return cid,w,d,True
        def distance(w,d): return str(d) if d is not None else '対象外' if w==0 else '未確定'
        while True:
            n1=core.count_pieces(board,1); n2=core.count_pieces(board,2)
            if n1 not in (n2,n2+1): raise ValueError('先手・後手の配置数が不正です')
            terminal=core.terminal_result(board)
            if terminal is not None and terminal[0] not in (0,1,2): raise ValueError('不正な終局盤面です')
            cid,w,d,found=lookup(board)
            player=core.get_current_player(board)
            print('\n'+'='*65)
            print(f'盤面ID: {cid} / 配置数: {n1+n2} / 手番: {"先手" if player==1 else "後手"}')
            two.print_board(board)
            for owner in (1,2):
                print(('先手' if owner==1 else '後手')+'持ち駒: '+ ' '.join(f'{s}={2-list(board[i]).count(owner)}' for i,s in enumerate(SIZES)))
            print('勝敗:',LABEL[w],'/ DTM:',distance(w,d))
            if not found: print('注意: DBに盤面がありません。到達可能性も未確認です。')
            moves=[]
            if terminal is not None:
                print('終局:',LABEL[terminal[0]],terminal[1])
                if found and w!=terminal[0]: print('警告: 終局判定とDBが不一致です')
            else:
                for layer,size,pos in core.get_legal_moves(board,player):
                    b=[list(x) for x in board]; b[layer][pos]=player
                    b=tuple(tuple(x) for x in b)
                    child,cw,cd,exists=lookup(b)
                    moves.append((layer,pos,b,child,cw,cd,exists))
                # 同じ正規化IDの着手は、層・位置の順で最初の1件を残す。
                raw_move_count = len(moves)
                unique_moves = {}
                for move in sorted(moves, key=lambda m: (m[0], m[1])):
                    unique_moves.setdefault(move[3], move)
                moves = list(unique_moves.values())

                def rank(m):
                    cw,cd=m[4:6]
                    if cw==player: return (0,cd if cd is not None else 99)
                    if cw==0: return (1,0)
                    if cw is None: return (2,0)
                    return (3,-cd if cd is not None else 0)
                moves.sort(key=lambda m:(rank(m),m[0],m[1]))
                complete=bool(moves) and all(m[4] is not None and (m[4]==0 or m[5] is not None) for m in moves)
                best=rank(moves[0]) if complete else None
                print('\n=== 合法手一覧 ===')
                for i,m in enumerate(moves,1):
                    l,pos,b,child,cw,cd,exists=m
                    mark='★' if best is not None and rank(m)==best else ' '
                    print(f'{i:2d}. {mark} {SIZES[l]} ({pos//3+1},{pos%3+1})  {LABEL[cw]}  DTM={distance(cw,cd)}  ID={child}'+(' [DB未登録]' if not exists else ''))
                print(f'合法手: {raw_move_count}件 / 正規化後: {len(moves)}件 / 重複除外: {raw_move_count-len(moves)}件')
                if raw_move_count > len(moves):
                    print("正規化により同一の状態となる盤面は統一しました。")
                if complete:
                    bw,bd=moves[0][4:6]
                    expected=(bw,None if bw==0 else bd+1)
                    if found and (w,d)!=expected: print(f'警告: 現盤面と遷移先の勝敗・DTMが不一致: 期待値={expected}')
                else: print('情報不足のため最善手を確定しません。')
            cmd=input('\n着手番号 / b=一手戻る / q=終了: ').strip().lower()
            if cmd=='q': break
            if cmd=='b':
                if history: board=history.pop()
                else: print('これ以上戻れません')
                continue
            if cmd.isdecimal() and 1<=int(cmd)<=len(moves):
                history.append(board); board=moves[int(cmd)-1][2]
            else: print('入力が不正です')

if __name__=='__main__': main()
