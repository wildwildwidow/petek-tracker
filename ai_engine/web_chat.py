"""Shared browser/TMA chat, grounded fallback when native tool calling fails."""
import asyncio
import json
import re

async def prepare_context(b, text, mid, guest):
    from miniapp import dashboard, match_context
    from ai_engine.tools import encode_result
    async def read(fn, *args):
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn,*args), 5)
        except Exception:
            return {'error':'Источник недоступен'}
    local, recent, knowledge = await asyncio.gather(
        read(dashboard,b,'ranked',30,0),
        read(getattr(b,'execute_tracker_tool',None),'tracker_get_recent_matches',{'limit':3}),
        read(getattr(b,'execute_tracker_tool',None),'tracker_search_game_knowledge',{'query':text[:160]}))
    facts={'ranked_30_days':{k:local[k] for k in ('stats','records','streak','heroes') if k in local},'recent_matches':recent,'game_knowledge':knowledge}
    target=mid or next(iter(re.findall(r'\b\d{7,18}\b',text)),None)
    if not target and isinstance(recent,list) and recent and isinstance(recent[0],dict):
        target=str(recent[0].get('match_id',''))
    if target and target.isdigit():
        facts['match']=await read(match_context,b,target)
        if guest and isinstance(facts['match'],dict) and 'base' in facts['match']:
            facts['match']={'base':facts['match']['base']}
    return encode_result(facts)

async def answer_chat(b,messages,guest):
    try:
        answer=await asyncio.wait_for(b.groq_tracker_completion(messages,public=guest),12)
        if isinstance(answer,str) and answer.strip(): return answer
        raise ValueError('empty answer')
    except Exception as exc:
        b.log.warning('Web AI tool path failed: %s HTTP=%s; grounded fallback',type(exc).__name__,getattr(getattr(exc,'response',None),'status_code',None))
    # The fallback receives the actual local statistics and retrieved game knowledge,
    # never pretends that a tool succeeded, and cannot execute any actions.
    fallback=[dict(m) for m in messages]
    fallback[0]['content']+='\nРезервный режим: инструменты недоступны. Используй только предоставленные справочные данные для игровых фактов и статистики. Если данных недостаточно, прямо скажи об этом. Не утверждай, что вызвал инструмент.'
    answer=await asyncio.wait_for(b.groq_completion(fallback,temperature=0.35),22)
    if not isinstance(answer,str) or not answer.strip(): raise ValueError('empty answer')
    return answer
