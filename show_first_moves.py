import argparse
import sqlite3
from pathlib import Path
from collections import Counter

LABEL = {0: '引き分け', 1: '先手必勝', 2: '後手必勝', None: '未確定'}


def main():
    parser = argparse.ArgumentParser(description='初手9種類の盤面と勝敗を表示')
    parser.add_argument('--db', default='gobblet_retrograde_transitions_full.db')
    args = parser.parse_args()
    path = Path(args.db).resolve()
    if not path.is_file():
        parser.error(f'DBが見つかりません: {path}')
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
        meta = dict(db.execute('SELECT key,value FROM metadata'))
        initial = db.execute('SELECT canonical,winner,dtm FROM states WHERE placed_count=0').fetchall()
        if len(initial) != 1:
            raise RuntimeError('初期盤面が一意に存在しません')
        root, winner, dtm = initial[0]
        rows = db.execute('''SELECT t.layer_idx,t.position,t.child,
            t.child_winner,t.child_dtm,s.canonical,s.winner,s.dtm,s.placed_count
            FROM transitions t LEFT JOIN states s ON s.canonical=t.child
            WHERE t.parent=? ORDER BY t.layer_idx,t.position''', (root,)).fetchall()
        print('DB:', path)
        print('解析モード:', meta.get('mode'), '状態:', meta.get('status'))
        print('初期盤面:', LABEL[winner])
        if meta.get('mode') != 'full' or meta.get('status') != 'complete':
            print('注意: 全解析が完了したDBではありません。')
        moves = {}
        for layer,pos,child,w,d,cid,sw,sd,n in rows:
            if layer not in range(3) or pos not in range(9):
                raise RuntimeError('不正な着手')
            if cid is not None and (n != 1 or (w,d) != (sw,sd)):
                raise RuntimeError(f'遷移先の情報が不一致: {child}')
            if cid is None and w is not None:
                raise RuntimeError(f'遷移先が存在しません: {child}')
            moves[layer,pos] = (child,w,d)
        if len(moves) != 27:
            raise RuntimeError(f'初手の合法手数が27ではありません: {len(moves)}')
        counts = Counter()
        best = []
        ids = set()
        print('\n=== 初手9種類 ===')
        for layer,size in enumerate(('大','中','小')):
            for name,positions in [('角',(0,2,6,8)),('辺',(1,3,5,7)),('中央',(4,))]:
                pos = positions[0]
                child,w,d = moves[layer,pos]
                if any(moves[layer,p] != (child,w,d) for p in positions):
                    raise RuntimeError(f'対称な初手の結果が不一致: {size}/{name}')
                ids.add(child)
                counts[w] += 1
                print(f'\n{size}コマ・{name}  ID={child}')
                cells = ['.']*9
                cells[pos] = f'R{layer}'
                for r in range(3):
                    print(' '.join(f'{x:>2}' for x in cells[r*3:r*3+3]))
                print('勝敗:', LABEL[w])
                print('DTM:', d if d is not None else ('対象外' if w == 0 else '未確定'))
                if winner is not None and w == winner:
                    if winner == 0 or dtm is None or (d is not None and d+1 == dtm):
                        best.append(f'{size}コマ・{name}')
        if len(ids) != 9:
            raise RuntimeError(f'正規化IDが9種類ではありません: {len(ids)}')
        print('\n=== 集計 ===')
        for w in (1,0,2,None):
            print(f'{LABEL[w]}: {counts[w]} 種類')
        print('\n最善の初手（保存された解析結果に基づく）:')
        print('\n'.join(best) if best else '未確定')


if __name__ == '__main__':
    main()
