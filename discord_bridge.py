"""Guild-scoped slash commands using the existing Discord gateway and tracker DB."""
import asyncio, time


def register(client, b, guild_id, channel_id):
    import discord
    from discord import app_commands
    from miniapp import dashboard, website_url
    from ai_engine.web_chat import prepare_context, answer_chat
    tree=app_commands.CommandTree(client)
    guild=discord.Object(id=guild_id)
    slots=asyncio.Semaphore(2)
    recent={}
    async def respond(i, kind, question=''):
        if i.guild_id != guild_id:
            await i.response.send_message('Нет доступа.',ephemeral=True); return
        await i.response.defer(thinking=True)
        try:
            if kind in ('ai','coach','roast'):
                now=time.monotonic()
                if len(recent)>1000: recent.clear()
                if slots.locked() or now-recent.get(i.user.id,-100)<10:
                    await i.followup.send('ИИ занят, повтори позже.'); return
                recent[i.user.id]=now
                async with slots:
                    try: facts=await asyncio.wait_for(prepare_context(b,question,None,True),7)
                    except Exception: facts='Данные временно недоступны.'
                    answer=await answer_chat(b,[{'role':'system','content':b.AI_SYSTEM_PROMPT+'\nНе выдумывай статистику. '+('Давай практические советы.' if kind=='coach' else 'Дружеский игровой юмор.' if kind=='roast' else '')},{'role':'user','content':'Справочные данные: '+facts},{'role':'user','content':question[:2000]}],True)
            elif kind=='site': answer=website_url() or 'Адрес сайта не настроен.'
            else:
                d=await asyncio.to_thread(dashboard,b,'ranked' if kind=='rank' else 'all',0,0)
                s=d['stats']; answer=f"Матчи: {s['games']} | Победы: {s['wins']} | Поражения: {s['losses']} | WR: {s['wr']}% | KDA: {s['kda']}"
                if kind=='matches': answer='\n'.join(f"#{m['match_id']} · {m['hero']} · {m['kills']}/{m['deaths']}/{m['assists']}" for m in d['matches'][:10]) or 'Матчей нет.'
                if kind=='heroes': answer='\n'.join(f"{h['hero']}: {h['games']} игр, WR {h['wr']}%" for h in d['heroes'][:15]) or 'Нет данных.'
                if kind=='shame': answer=f"Рекорд смертей: {d['records']['deaths']}"
                if kind=='achievements': answer=f"Опыт: {d['progress']['xp']} · Уровень: {d['progress']['level']} · {d['progress']['title']}\nДо уровня: {d['progress']['next_xp']} XP\n24ч: {d['progress']['daily']['games']}/3 игр · 7д: {d['progress']['weekly']['wins']}/5 побед"
                if kind=='status': answer=str(d['activity'].get('status') or 'Смотри актуальную активность на сайте: '+website_url())
            answer=str(answer or 'Пока нет данных.')
            titles={'petek':'Профиль Петька','stats':'Статистика','matches':'Последние матчи','heroes':'Герои','rank':'Рейтинг','achievements':'Достижения','shame':'Зал позора','site':'Сайт','status':'Сейчас','ai':'Игровой помощник','coach':'Тренер','roast':'Прожарка'}
            for offset in range(0,len(answer),3500):
                embed=discord.Embed(title=titles.get(kind,'Petek Tracker'),description=answer[offset:offset+3500],colour=0xA98BE8)
                embed.set_footer(text='PETEK TRACKER • Deadlock')
                await i.followup.send(embed=embed,allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            b.log.exception('Discord command failed: %s',kind)
            await i.followup.send('Сервис временно недоступен.')
    def add(name, description):
        async def handler(interaction: discord.Interaction): await respond(interaction,name)
        tree.add_command(app_commands.Command(name=name,description=description,callback=handler),guild=guild)
    for name in ('petek','stats','matches','heroes','rank','achievements','shame','site','status'): add(name,'Petek Tracker: '+name)
    @tree.command(name='ai',description='Вопрос игровому ИИ',guild=guild)
    async def ai(interaction: discord.Interaction, question: str): await respond(interaction,'ai',question)
    @tree.command(name='coach',description='Совет тренера',guild=guild)
    async def coach(interaction: discord.Interaction, question: str='Как улучшить игру?'): await respond(interaction,'coach',question)
    @tree.command(name='roast',description='Игровая прожарка',guild=guild)
    async def roast(interaction: discord.Interaction): await respond(interaction,'roast','Пошути о последних матчах Петька.')
    synced=False
    async def sync():
        nonlocal synced
        if not synced:
            await tree.sync(guild=guild); synced=True
    async def notify(match):
        if not channel_id or not client.is_ready(): return
        channel=client.get_channel(channel_id)
        if channel is None or getattr(getattr(channel,'guild',None),'id',None)!=guild_id: return
        await channel.send(f"Deadlock · матч #{match['match_id']} · {b.hero_name(match['hero_id'])} · {match['player_kills']}/{match['player_deaths']}/{match['player_assists']}",allowed_mentions=discord.AllowedMentions.none())
    return sync,notify
