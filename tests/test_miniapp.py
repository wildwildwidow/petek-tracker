import hashlib,hmac,json
from urllib.parse import urlencode
import pytest
from miniapp import authenticate,summary

def signed():
    d={'auth_date':'1000','user':json.dumps({'id':123})}
    key=hmac.new(b'WebAppData',b'token',hashlib.sha256).digest()
    d['hash']=hmac.new(key,'\n'.join(f'{k}={v}' for k,v in sorted(d.items())).encode(),hashlib.sha256).hexdigest()
    return urlencode(d)

def test_auth():
    assert authenticate(signed(),'token',1001)==123
    with pytest.raises(ValueError): authenticate(signed(),'wrong',1001)
    with pytest.raises(ValueError): authenticate(signed(),'token',5000)
    with pytest.raises(ValueError): authenticate(signed()+'&auth_date=1001','token',1001)

def test_wr():
    assert summary([{'outcome':1},{'outcome':2},{'outcome':3}])['wr']==50
    assert summary([])['wr'] is None

def test_invalid_user():
    with pytest.raises((ValueError,KeyError)):
        authenticate('auth_date=1000','token',1000)

def test_dashboard_pagination(tmp_path):
    import sqlite3,time
    from miniapp import dashboard
    from types import SimpleNamespace
    db=tmp_path/'db.sqlite'
    def connect(): return sqlite3.connect(db)
    with connect() as c:
        c.execute('CREATE TABLE matches(match_id INTEGER PRIMARY KEY,start_time INTEGER,outcome INTEGER,kills INTEGER,deaths INTEGER,assists INTEGER,hero_id INTEGER,duration INTEGER,net_worth INTEGER)')
        c.executemany('INSERT INTO matches VALUES(?,?,?,?,?,?,?,?,?)',[(i,int(time.time())-i,1,2,3,4,5,600,1000) for i in range(1,62)])
    b=SimpleNamespace(connect_db=connect,hero_name=str,ACCOUNT_ID=1,current_activity_snapshot=lambda:{})
    d=dashboard(b,'all',0,1)
    assert d['stats']['games']==61 and len(d['matches'])==11 and d['pages']==2
    assert dashboard(b,'ranked',0)['stats']['games']==0
    assert dashboard(b,'all',0,999)['page']==1

def test_url(monkeypatch):
    from miniapp import url
    monkeypatch.setenv('RAILWAY_PUBLIC_DOMAIN','example.up.railway.app')
    monkeypatch.delenv('MINIAPP_URL',raising=False)
    assert url()=='https://example.up.railway.app'
    monkeypatch.setenv('MINIAPP_URL','http://example.com')
    assert url()==''

@pytest.mark.asyncio
async def test_http_server(monkeypatch,tmp_path):
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from aiohttp import ClientSession
    from miniapp import start
    monkeypatch.setenv('PORT','0')
    monkeypatch.setenv('MINIAPP_URL','https://example.com')
    app=SimpleNamespace(bot_data={},bot=SimpleNamespace(set_chat_menu_button=AsyncMock()))
    import sqlite3
    db=tmp_path/'public.db'
    def connect(): return sqlite3.connect(db)
    with connect() as c:
        c.execute('CREATE TABLE matches(match_id INTEGER PRIMARY KEY,start_time INTEGER,outcome INTEGER,kills INTEGER,deaths INTEGER,assists INTEGER,hero_id INTEGER,duration INTEGER,net_worth INTEGER)')
    b=SimpleNamespace(BOT_TOKEN='token',BOT_VERSION='7.1',log=logging.getLogger('test'),connect_db=connect,DB_PATH=str(db),ACCOUNT_ID=1,hero_name=str,current_activity_snapshot=lambda:{},get_setting=lambda k:None)
    b.execute_tracker_tool=lambda *args: []
    b.AI_SYSTEM_PROMPT='test'
    b.groq_tracker_completion=AsyncMock(return_value='Ответ тестовой модели')
    import telegram
    monkeypatch.setattr(telegram,'MenuButtonWebApp',lambda **kw:kw,raising=False)
    monkeypatch.setattr(telegram,'WebAppInfo',lambda url:url,raising=False)
    await start(app,b)
    runner=app.bot_data['miniapp_runner']
    try:
        port=runner.addresses[0][1]
        async with ClientSession() as session:
            base=f'http://127.0.0.1:{port}'
            async with session.get(base+'/healthz') as r:
                assert r.status==200 and (await r.json())['version']=='7.1'
            async with session.get(base+'/') as r:
                assert r.status==200 and 'PETEK' in await r.text()
            async with session.get(base+'/static/app.js') as r:
                assert r.status==200
            async with session.get(base+'/api/dashboard') as r:
                assert r.status==200 and (await r.json())['stats']['games']==0
            async with session.post(base+'/api/chat',json={'text':'Привет','persona':'adaptive'}) as r:
                assert r.status==200 and (await r.json())['answer']=='Ответ тестовой модели'
            async with session.post(base+'/api/preferences',json={'daily':False}) as r:
                assert r.status==403
            async with session.get(base+'/api/dashboard',headers={'X-Telegram-Init-Data':'invalid'}) as r:
                assert r.status==401
        app.bot.set_chat_menu_button.assert_awaited_once()
    finally: await runner.cleanup()

@pytest.mark.asyncio
async def test_group_entry(monkeypatch):
    import telegram
    monkeypatch.setattr(telegram,"WebAppInfo",lambda url:url,raising=False)
    from miniapp import command
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    monkeypatch.setenv('MINIAPP_URL','https://example.com')
    reply=AsyncMock()
    update=SimpleNamespace(effective_chat=SimpleNamespace(type='supergroup'),effective_message=SimpleNamespace(reply_text=reply))
    ctx=SimpleNamespace(application=SimpleNamespace(bot_data={'miniapp_runner':True}),bot=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username='TrackerBot'))))
    await command(update,ctx)
    assert reply.call_args.kwargs['reply_markup'].inline_keyboard[0][0].url=='https://t.me/TrackerBot?startapp'

def test_match_context_and_link(tmp_path):
    import sqlite3
    from types import SimpleNamespace
    from miniapp import match_context,main_link
    from aiohttp.web import HTTPNotFound
    def connect(): return sqlite3.connect(tmp_path/'matches.db')
    with connect() as c:
        c.execute('CREATE TABLE matches(match_id INTEGER PRIMARY KEY,start_time INTEGER,outcome INTEGER,kills INTEGER,deaths INTEGER,assists INTEGER,hero_id INTEGER,duration INTEGER,net_worth INTEGER)')
        c.execute('INSERT INTO matches VALUES(42,1000,1,3,4,5,6,700,800)')
    b=SimpleNamespace(connect_db=connect,hero_name=str)
    assert match_context(b,'42')['base']['kills']==3
    with pytest.raises(HTTPNotFound): match_context(b,'43')
    assert main_link('TrackerBot',42)=='https://t.me/TrackerBot?startapp=match_42'

def test_browser_auth():
    from miniapp import authenticate_browser
    d={'id':'123','auth_date':'1000','first_name':'Test'}
    d['hash']=hmac.new(hashlib.sha256(b'token').digest(),'\n'.join(f'{k}={v}' for k,v in sorted(d.items())).encode(),hashlib.sha256).hexdigest()
    raw=urlencode(d)
    assert authenticate_browser(raw,'token',1001)==123
    with pytest.raises(ValueError): authenticate_browser(raw,'wrong',1001)
    with pytest.raises(ValueError): authenticate_browser(raw,'token',5000)
    with pytest.raises(ValueError): authenticate_browser(raw+'&id=456','token',1001)
