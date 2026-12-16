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

def restore(conn):
    """One-time migration of cached history, newest labels win."""
    import json
    ensure(conn)
    conn.execute('CREATE TABLE IF NOT EXISTS match_mode_migration (done INTEGER PRIMARY KEY)')
    if conn.execute('SELECT 1 FROM match_mode_migration WHERE done=2').fetchone(): return
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deadchaps_api_snapshots'").fetchone(): return
    for (raw,) in conn.execute("SELECT payload_json FROM deadchaps_api_snapshots WHERE endpoint LIKE '/players/%/matches' OR endpoint='/matches' ORDER BY saved_at ASC"):
        try: payload=json.loads(raw)
        except (ValueError,TypeError): continue
        if isinstance(payload,dict): remember(conn,payload)
    conn.execute('INSERT OR IGNORE INTO match_mode_migration VALUES (2)')

def coverage(conn):
    ensure(conn)
    counts={k:0 for k in MODES}
    for mode,n in conn.execute("SELECT COALESCE(v.mode,'unknown'),COUNT(*) FROM matches m LEFT JOIN match_modes_verified v ON v.match_id=m.match_id GROUP BY 1"):
        counts[mode]=n
        counts['all']+=n
    return counts
