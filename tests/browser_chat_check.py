"""Local browser regression: python tests/browser_chat_check.py (Playwright + Chromium)."""
from pathlib import Path
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[1]/'miniapp_static'
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox','--no-proxy-server'])
    for telegram,width in [(False,1440),(True,390)]:
        page=browser.new_page(viewport={'width':width,'height':850}); errors=[]; requests=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        if telegram: page.add_init_script("window.Telegram={WebApp:{initData:'test',ready(){},expand(){}}}")
        def route(r):
            path=r.request.url.split('?')[0]
            if 'telegram.org' in path: return r.fulfill(body='',content_type='application/javascript')
            if path.endswith('/api/chat'):
                requests.append(r.request.post_data_json); return r.fulfill(json={'answer':'**Разбор** <img src=x onerror=alert(1)>'})
            if '/api/dashboard' in path: return r.fulfill(status=503,json={'error':'test offline'})
            if '/static/' in path: return r.fulfill(path=root/path.rsplit('/',1)[1])
            return r.fulfill(path=root/'index.html',content_type='text/html')
        page.route('**/*',route);page.goto('http://127.0.0.1:8765/web');page.locator('nav [data-tab=ai]').click();page.locator('.chat-form textarea').fill('Проверка');page.locator('.chat-form textarea').press('Enter');page.locator('.assistant-message strong').wait_for();assert requests[0]['text']=='Проверка';assert page.locator('#messages img').count()==0;assert not errors,errors;page.locator('[data-prompt]').first.click();page.wait_for_function("document.querySelectorAll('.assistant-message').length===2");assert len(requests)==2;page.close()
    browser.close()
print('Browser chat: desktop + Telegram simulation passed')
