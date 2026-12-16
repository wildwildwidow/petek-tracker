"""Authoritative mode labels from DeadChaps player history; never infer ranked."""
MODES = {'ranked':'Ranked','unranked':'Unranked','brawl':'Street Brawl','customs':'Customs','unknown':'Не определён','all':'Все режимы'}

def ensure(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS match_modes_verified (match_id INTEGER PRIMARY KEY, mode TEXT NOT NULL)')

def remember(conn, payload):
    ensure(conn)
    if payload.get('protected'): return 0
    rows=[]
    for item in payload.get('matches') or []:
        if not isinstance(item,dict) or item.get('mode') not in ('ranked','unranked','brawl','customs'): continue
        try: mid=int(item['match_id'])
        except (KeyError,ValueError,TypeError): continue
        if mid>0: rows.append((mid,item['mode']))
    conn.executemany('INSERT INTO match_modes_verified VALUES (?,?) ON CONFLICT(match_id) DO UPDATE SET mode=excluded.mode',rows)
    return len(rows)

def condition(mode):
    if mode=='all': return '1=1',[]
    if mode=='unknown': return 'match_id NOT IN (SELECT match_id FROM match_modes_verified)',[]
    if mode not in MODES: raise ValueError('Unknown mode')
    return 'match_id IN (SELECT match_id FROM match_modes_verified WHERE mode=?)',[mode]

def reconcile(conn):
    """Use explicit Valve mode enums already persisted by the history API."""
    ensure(conn)
    columns={r[1] for r in conn.execute('PRAGMA table_info(matches)')}
    if not {'game_mode','match_mode'} <= columns: return
    conn.execute("""INSERT INTO match_modes_verified(match_id,mode)
        SELECT match_id, CASE WHEN game_mode=4 THEN 'brawl'
          WHEN match_mode=2 THEN 'customs' WHEN game_mode=1 AND match_mode=4 THEN 'ranked'
          WHEN game_mode=1 AND match_mode=1 THEN 'unranked' END
        FROM matches WHERE game_mode=4 OR match_mode=2 OR (game_mode=1 AND match_mode IN (1,4))
        ON CONFLICT(match_id) DO UPDATE SET mode=excluded.mode WHERE mode<>excluded.mode""")
    # Explicit noncompetitive modes must not inherit a stale ranked label.
    conn.execute("DELETE FROM match_modes_verified WHERE match_id IN (SELECT match_id FROM matches WHERE game_mode<>4 AND match_mode IN (3,5,6,7,8))")

def restore(conn):
    """One-time migration of cached history, newest labels win."""
    import json
    ensure(conn)
    conn.execute('CREATE TABLE IF NOT EXISTS match_mode_migration (done INTEGER PRIMARY KEY)')
    if conn.execute('SELECT 1 FROM match_mode_migration WHERE done=2').fetchone():
        reconcile(conn); return
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deadchaps_api_snapshots'").fetchone():
        reconcile(conn); return
    for (raw,) in conn.execute("SELECT payload_json FROM deadchaps_api_snapshots WHERE endpoint LIKE '/players/%/matches' OR endpoint='/matches' ORDER BY saved_at ASC"):
        try: payload=json.loads(raw)
        except (ValueError,TypeError): continue
        if isinstance(payload,dict): remember(conn,payload)
    conn.execute('INSERT OR IGNORE INTO match_mode_migration VALUES (2)')
    reconcile(conn)

def coverage(conn):
    ensure(conn)
    counts={k:0 for k in MODES}
    for mode,n in conn.execute("SELECT COALESCE(v.mode,'unknown'),COUNT(*) FROM matches m LEFT JOIN match_modes_verified v ON v.match_id=m.match_id GROUP BY 1"):
        counts[mode]=n
        counts['all']+=n
    return counts
