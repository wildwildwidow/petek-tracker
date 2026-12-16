"""Manual refresh: python -m ai_engine.update (stop other writers if needed)."""
import asyncio, json

async def main():
    import bot
    await asyncio.to_thread(bot.init_db)
    result=await bot.refresh_game_knowledge(force=True)
    print(json.dumps(result,ensure_ascii=False))
    if result['failed']:
        raise SystemExit(1)

if __name__=='__main__':
    asyncio.run(main())
