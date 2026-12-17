"""Deterministic progression; no duplicate XP on reimport."""
import time

def calculate(rows, now=None):
    now=time.time() if now is None else now
    rows=list({r.get('match_id',i):r for i,r in enumerate(rows) if r['outcome'] in (1,2)}.values())
    xp=sum(100+50*(r['outcome']==1) for r in rows)
    def window(seconds):
        subset=[r for r in rows if now-seconds<=r['start_time']+(r.get('duration') or 0)<=now]
        return {'games':len(subset),'wins':sum(r['outcome']==1 for r in subset)}
    wins=sum(r['outcome']==1 for r in rows)
    goals=[('Первый шаг',len(rows),1),('Ветеран',len(rows),100),('Победитель',wins,50),('Машина фрагов',max((r.get('kills') or 0 for r in rows),default=0),20)]
    level=min(1000,1+xp//1000)
    title=next(name for threshold,name in [(1000,"Бессмертный"),(750,"Архонт"),(500,"Миф"),(250,"Мастер"),(100,"Чемпион"),(50,"Легенда"),(10,"Ветеран"),(3,"Оперативник"),(1,"Новобранец")] if level>=threshold)
    return {'xp':xp,'level':level,'next_xp':0 if level==1000 else 1000-xp%1000,'max_level':1000,'title':title,'daily':window(86400),'weekly':window(604800),'goals':[{'name':n,'value':v,'target':t} for n,v,t in goals]}
