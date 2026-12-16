import asyncio, json

async def dispatch(name, raw, schemas, sync_handler, async_handler):
    schema=next((s['function']['parameters'] for s in schemas if s['function']['name']==name),None)
    if schema is None: return {'error':'Unknown tool'}
    try:
        if raw and (not isinstance(raw,str) or len(raw)>8192): raise ValueError()
        args=json.loads(raw or '{}')
        if not isinstance(args,dict): raise ValueError()
        props=schema.get('properties',{})
        if set(args)-set(props) or set(schema.get('required',[]))-set(args): raise ValueError()
        for k,v in args.items():
            p=props[k]; t=p.get('type')
            if t=='integer' and (type(v) is not int or v<p.get('minimum',-10**18) or v>p.get('maximum',10**18)): raise ValueError()
            if t=='string' and (not isinstance(v,str) or not p.get('minLength',0)<=len(v)<=p.get('maxLength',200)): raise ValueError()
            if 'enum' in p and v not in p['enum']: raise ValueError()
    except (ValueError,TypeError): return {'error':'Invalid tool arguments'}
    try:
        if name in {'tracker_fetch_player_hero_stats','tracker_get_meta_builds','tracker_get_counter_stats','tracker_get_synergy_stats'}:
            return await asyncio.wait_for(async_handler(name,args),8)
        return await asyncio.wait_for(asyncio.to_thread(sync_handler,name,args),5)
    except Exception:
        return {'error':'Source unavailable or timed out; do not infer missing data'}

def encode_result(result):
    raw=json.dumps(result,ensure_ascii=False,default=str)
    if len(raw)<=18000: return raw
    if isinstance(result,list):
        items=[]
        for item in result:
            if len(json.dumps(items+[item],ensure_ascii=False,default=str))>17000: break
            items.append(item)
        return json.dumps({'partial':True,'results':items},ensure_ascii=False,default=str)
    return json.dumps({'partial':True,'excerpt':raw[:16000]},ensure_ascii=False)
