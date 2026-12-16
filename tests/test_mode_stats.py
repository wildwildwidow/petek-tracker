import sqlite3
import mode_stats

def test_modes_are_exclusive():
    with sqlite3.connect(':memory:') as c:
        c.execute('CREATE TABLE matches(match_id INTEGER)')
        c.executemany('INSERT INTO matches VALUES (?)',[(1,),(2,),(3,)])
        mode_stats.remember(c,{'matches':[{'match_id':1,'mode':'ranked'},{'match_id':2,'mode':'unranked'},{'match_id':3,'mode':'public'}]})
        for mode,expected in [('ranked',1),('unranked',2),('unknown',3)]:
            sql,args=mode_stats.condition(mode)
            assert c.execute('SELECT match_id FROM matches WHERE '+sql,args).fetchall()==[(expected,)]
        assert mode_stats.remember(c,{'protected':True,'matches':[{'match_id':3,'mode':'ranked'}]})==0

def test_restore_batch_and_coverage():
    import json
    with sqlite3.connect(':memory:') as c:
        c.execute('CREATE TABLE matches(match_id INTEGER)')
        c.executemany('INSERT INTO matches VALUES (?)',[(1,),(2,),(3,)])
        c.execute('CREATE TABLE deadchaps_api_snapshots(endpoint TEXT,payload_json TEXT,saved_at INTEGER)')
        c.execute('CREATE TABLE match_mode_migration(done INTEGER PRIMARY KEY)')
        c.execute('INSERT INTO match_mode_migration VALUES (1)')
        c.execute('INSERT INTO deadchaps_api_snapshots VALUES (?,?,?)',('/matches',json.dumps({'matches':[{'match_id':1,'mode':'ranked'},{'match_id':2,'mode':'unranked'}]}),1))
        mode_stats.restore(c)
        assert mode_stats.coverage(c)=={'ranked':1,'unranked':1,'brawl':0,'customs':0,'unknown':1,'all':3}


def test_recover_ranked_from_valve_history():
    with sqlite3.connect(':memory:') as c:
        c.execute('CREATE TABLE matches(match_id INTEGER PRIMARY KEY,game_mode INTEGER,match_mode INTEGER)')
        c.executemany('INSERT INTO matches VALUES(?,?,?)',[(i,1,4) for i in range(1,201)]+[(201,1,1),(202,4,4),(203,1,2),(204,1,3),(205,None,None)])
        mode_stats.remember(c,{'matches':[{'match_id':204,'mode':'ranked'}]})
        mode_stats.restore(c)
        assert mode_stats.coverage(c)=={'ranked':200,'unranked':1,'brawl':1,'customs':1,'unknown':2,'all':205}
        mode_stats.restore(c)
        assert mode_stats.coverage(c)['ranked']==200
