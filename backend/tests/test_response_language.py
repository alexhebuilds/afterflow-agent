import asyncio
from types import SimpleNamespace

from app.response_language import (
    detect_response_language,
    locale_for_language,
    localize_response,
)


def test_script_fallback_detects_common_response_languages():
    assert detect_response_language("如何连接 Wi-Fi？") == "zh-CN"
    assert detect_response_language("Wi-Fi に接続する方法は？") == "ja"
    assert detect_response_language("Wi-Fi에 어떻게 연결하나요?") == "ko"
    assert detect_response_language("Как подключиться к Wi-Fi?") == "ru"
    assert locale_for_language("ja-JP") == "en"


def test_zh_and_en_responses_do_not_add_a_translation_call(monkeypatch):
    async def unexpected(*_args, **_kwargs):
        raise AssertionError("translation call should not run")

    monkeypatch.setattr("app.response_language.plain_text", unexpected)
    response = {"content": "Already grounded.", "response_language": "en"}

    assert asyncio.run(localize_response(response)) == response


def test_other_languages_use_one_bounded_localization_call(monkeypatch):
    calls = []

    async def translate(prompt, data, **kwargs):
        calls.append((prompt, data, kwargs))
        return SimpleNamespace(content="Conecta el producto a una red Wi-Fi de 2,4 GHz.")

    monkeypatch.setattr("app.response_language.plain_text", translate)
    response = {
        "content": "Connect the product to a 2.4 GHz Wi-Fi network.",
        "response_language": "es-ES",
        "response_type": "text",
    }

    localized = asyncio.run(localize_response(response))

    assert localized["content"].startswith("Conecta")
    assert localized["response_type"] == "text"
    assert len(calls) == 1
    assert calls[0][2]["role"] == "translate"
