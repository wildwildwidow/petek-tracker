from progression import calculate

def test_progression():
    p=calculate([{'outcome':1,'start_time':99900,'duration':50},{'outcome':2,'start_time':100,'duration':50}],100000)
    assert p['xp']==250 and p['level']==1
    assert p['daily']=={'games':1,'wins':1}
    assert p['weekly']=={'games':2,'wins':1}

def test_lifetime_dedup_and_unknown():
    row={'match_id':1,'outcome':1,'start_time':100,'duration':50,'kills':20}
    p=calculate([row,row,dict(row,match_id=2,outcome=3)],200)
    assert p['xp']==150 and p['next_xp']==850
    assert p['goals'][-1]['value']==20
