#!/usr/bin/env python3
"""Layered retrograde analysis. Original terminal DB is read-only."""
import argparse
import sqlite3
from pathlib import Path
from collections import Counter
from functools import lru_cache
import check_one_ply_predecessors as core
import check_two_ply_predecessors as two


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', default='gobblet_term_filtered.db')
    p.add_argument('--out', default='gobblet_retrograde_transitions_test.db')
    p.add_argument('--full', action='store_true')
    p.add_argument('--per-reason', type=int, default=10)
    p.add_argument('--offset', type=int, default=0)
    p.add_argument('--show', type=int, default=5)
    p.add_argument('--batch', type=int, default=10000)
    a = p.parse_args()
    if min(a.per_reason,a.batch)<1 or min(a.offset,a.show)<0:
        p.error('invalid limits')
    src, dst = Path(a.db).resolve(), Path(a.out).resolve()
    if not src.is_file() or dst.exists() or src == dst:
        p.error('source must exist; output must be a new file')
    states,index = core.build_single_size_states()
    def board(cid): return core.decode_board(cid,states)
    def moves(cid):
        b=board(cid); player=core.get_current_player(b)
        for layer,size,pos in core.get_legal_moves(b,player):
            c=[list(x) for x in b]; c[layer][pos]=player
            child,_,transform=two.normalize_board(c,index)
            yield layer,size,pos,child,transform
    with sqlite3.connect(src.as_uri()+'?mode=ro',uri=True) as source, sqlite3.connect(dst) as db:
        db.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=NORMAL;
        CREATE TABLE states(canonical INTEGER PRIMARY KEY, placed_count INTEGER NOT NULL,
          player INTEGER NOT NULL, winner INTEGER, dtm INTEGER, reason TEXT);
        CREATE INDEX states_layer ON states(placed_count,canonical);
        CREATE TABLE candidates(canonical INTEGER PRIMARY KEY);
        CREATE TABLE transitions(parent INTEGER, child INTEGER, player INTEGER,
          layer_idx INTEGER, size INTEGER, position INTEGER, transform TEXT,
          child_winner INTEGER, child_dtm INTEGER,
          PRIMARY KEY(parent,layer_idx,position));
        CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT);
        ''')
        db.executemany('INSERT INTO metadata VALUES(?,?)', [('mode','full' if a.full else 'sample'),('status','running'),('source',str(src))]); db.commit()
        # Seed all selected terminal rows once. No copies of board arrays on disk.
        queries=[('SELECT canonical,winner,reason,placed_count FROM terminals_turn_valid',())] if a.full else [
          ('SELECT canonical,winner,reason,placed_count FROM terminals_turn_valid WHERE reason=? ORDER BY canonical LIMIT ? OFFSET ?', (r,a.per_reason,a.offset)) for r in ('line','draw','no_legal_move')]
        total=0
        for sql,params in queries:
            cur=source.execute(sql,params)
            while True:
                rows=cur.fetchmany(a.batch)
                if not rows: break
                data=[]
                for cid,w,r,n in rows:
                    if w not in (0,1,2) or not 0<=n<=12: raise RuntimeError(f'invalid seed {cid}')
                    if not a.full:
                        b=board(cid)
                        if core.terminal_result(b)!=(w,r) or core.placed_count(b)!=n or core.canonical_index_from_board(b,index)!=cid: raise RuntimeError(f'seed mismatch {cid}')
                    data.append((cid,n,1+n%2,w,0 if w else None,r))
                db.executemany('INSERT INTO states VALUES(?,?,?,?,?,?)',data); db.commit(); total+=len(data)
                print(f'seeds={total:,}',flush=True)
        if not total: raise RuntimeError('no seeds')
        @lru_cache(maxsize=100000)
        def result(cid):
            row=db.execute('SELECT winner,dtm FROM states WHERE canonical=?',(cid,)).fetchone()
            return row if row is not None else (None,None)
        for n in range(12,-1,-1):
            result.cache_clear()
            # Candidates were generated from the already finalized layer n+1.
            last=-1; counts=Counter()
            while True:
                rows=db.execute('SELECT canonical FROM candidates WHERE canonical>? ORDER BY canonical LIMIT ?',(last,a.batch)).fetchall()
                if not rows: break
                for (cid,) in rows:
                    last=cid; b=board(cid); player=core.get_current_player(b)
                    if core.placed_count(b)!=n or core.terminal_result(b) is not None: raise RuntimeError(f'invalid parent {cid}')
                    edges=list(moves(cid)); children={e[3] for e in edges}
                    if not children: raise RuntimeError(f'no moves {cid}')
                    outcomes={c:result(c) for c in children}
                    unknown=any(w is None for w,d in outcomes.values())
                    wins=[d for w,d in outcomes.values() if w==player]
                    if unknown:
                        if a.full: raise RuntimeError(f'missing child of {cid}')
                        # A sampled win is proven, but exact distance is not.
                        w,d=(player,None) if wins else (None,None)
                    elif wins:
                        w,d=player,1+min(wins) if all(x is not None for x in wins) else None
                    elif any(w==0 for w,d in outcomes.values()): w,d=0,None
                    else:
                        ds=[d for w,d in outcomes.values()]; w,d=3-player,1+max(ds) if all(x is not None for x in ds) else None
                    db.execute('INSERT INTO states VALUES(?,?,?,?,?,NULL)',(cid,n,player,w,d)); counts[w]+=1
                    if n<3:
                        db.executemany('INSERT INTO transitions VALUES(?,?,?,?,?,?,?,?,?)',[(cid,c,player,l,s,pos,t,*outcomes[c]) for l,s,pos,c,t in edges])
                db.commit()
            db.execute('DELETE FROM candidates'); db.commit()
            # Reverse generation from every state at this layer, including draws and unknowns.
            last=-1; expanded=0
            if n:
                while True:
                    rows=db.execute('SELECT canonical FROM states WHERE placed_count=? AND canonical>? ORDER BY canonical LIMIT ?',(n,last,a.batch)).fetchall()
                    if not rows: break
                    for (cid,) in rows:
                        last=cid; b=board(cid)
                        preds,_=two.get_normalized_predecessors(b,cid,states,index)
                        db.executemany('INSERT OR IGNORE INTO candidates VALUES(?)',[(x['canonical'],) for x in preds])
                    db.commit(); expanded+=len(rows)
                    print(f'layer={n} expanded={expanded:,}',flush=True)
            print(f'layer={n} nonterminal outcomes={dict(counts)}',flush=True)
        db.execute("UPDATE metadata SET value='complete' WHERE key='status'"); db.commit()
        print('\n=== Results ===')
        for row in db.execute('SELECT placed_count,winner,COUNT(*) FROM states WHERE placed_count<=3 GROUP BY placed_count,winner ORDER BY placed_count,winner'): print(row)
        print('Recorded moves:',db.execute('SELECT COUNT(*) FROM transitions').fetchone()[0])
        for cid,d in db.execute('SELECT canonical,dtm FROM states WHERE placed_count=3 AND winner=1 ORDER BY canonical LIMIT ?',(a.show,)):
            print(f'\nP1 winning board: {cid}, DTM={d}'); two.print_board(board(cid))
        print('Initial:',db.execute('SELECT canonical,winner,dtm FROM states WHERE placed_count=0').fetchall())
        print('Output:',dst)
        if not a.full: print('Sample only: NULL winner means unknown; NULL DTM means unknown or draw. Not a complete enumeration.')

if __name__=='__main__': main()
