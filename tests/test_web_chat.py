import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from ai_engine.web_chat import answer_chat

@pytest.mark.asyncio
async def test_grounded_fallback():
    b=SimpleNamespace(log=logging.getLogger('test'),groq_tracker_completion=AsyncMock(side_effect=RuntimeError()),groq_completion=AsyncMock(return_value='Матч найден'))
    messages=[{'role':'system','content':'Факты'},{'role':'user','content':'Матч 42: победа'}]
    assert await answer_chat(b,messages,True)=='Матч найден'
    b.groq_tracker_completion.assert_awaited_once_with(messages,public=True)
    assert b.groq_completion.call_args.args[0][1]==messages[1]
    assert 'инструменты недоступны' in b.groq_completion.call_args.args[0][0]['content']
    assert messages[0]['content']=='Факты'

@pytest.mark.asyncio
async def test_native_success():
    b=SimpleNamespace(groq_tracker_completion=AsyncMock(return_value='Ответ'),groq_completion=AsyncMock())
    assert await answer_chat(b,[],False)=='Ответ'
    b.groq_completion.assert_not_called()

@pytest.mark.asyncio
async def test_context_missing_optional_tools(monkeypatch):
    import miniapp
    from ai_engine.web_chat import prepare_context
    monkeypatch.setattr(miniapp,'dashboard',lambda *a: {'stats':{'games':32}})
    result=await prepare_context(SimpleNamespace(), 'Привет', None, True)
    assert '32' in result and 'Источник недоступен' in result
