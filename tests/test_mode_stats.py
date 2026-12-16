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
