import json, pytest
from ai_engine.tools import dispatch, encode_result

@pytest.mark.asyncio
async def test_dispatch_validation():
    schemas=[{'function':{'name':'read','parameters':{'properties':{'limit':{'type':'integer','minimum':1,'maximum':20}},'required':['limit']}}}]
    def read(name,args): return args
    assert await dispatch('read','{"limit":2}',schemas,read,None)=={'limit':2}
    for name,raw in [('bad','{}'),('read','{"limit":true}'),('read','{"limit":100}'),('read','{}')]:
        assert 'error' in await dispatch(name,raw,schemas,read,None)

def test_truncated_result_valid_json():
    assert json.loads(encode_result({'x':'a'*30000}))['partial']

def test_knowledge_same_timestamp_update():
    import sqlite3
    from ai_engine.knowledge import KnowledgeIndex
    db=sqlite3.connect(':memory:')
    db.execute('create table game_knowledge(category,item_key,display_name,payload_json,updated_at)')
    db.execute('insert into game_knowledge values(?,?,?,?,?)',('heroes','1','Hero','{"value":"alpha"}',1))
    idx=KnowledgeIndex()
    assert idx.search(lambda:db,{},'alpha')
    db.execute('update game_knowledge set payload_json=?',('{"value":"beta"}',))
    assert not idx.search(lambda:db,{},'alpha')
    assert idx.search(lambda:db,{},'beta')
    db.close()
