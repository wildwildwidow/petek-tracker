from progression import calculate

def test_level_cap():
    p=calculate([{'match_id':i,'outcome':1,'start_time':1} for i in range(7000)],2)
    assert p['level']==1000 and p['next_xp']==0 and p['xp']==1050000
    assert p['title']=='Бессмертный'
