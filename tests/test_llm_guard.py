from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from ankiloom.config import DictionarySourceConfig, LLMConfig, LLMProviderConfig
from ankiloom.dict_engine.tier_l3 import L3LlmParser
from ankiloom.llm.client import LLMClient, LLMRequestError, _strip_json_fences
from ankiloom.models import ErrorCode

MESSY_LEGACY_HTML = """
<div class="legacy">
  <b>食べる</b> [たべる]
  <a href="sound://taberu_real.mp3">Play Word</a>
  <p>【他下一】吃；进食。</p>
  <p>朝ごはんを食べる。（吃早饭。） <a href="sound://ex_taberu_real.mp3">Play Ex</a></p>
</div>
""".strip()


def _make_mock_llm_client(handler) -> LLMClient:
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport)
    cfg = LLMConfig(
        default_provider="local_ollama",
        providers={
            "local_ollama": LLMProviderConfig(
                base_url="http://127.0.0.1:11434/v1",
                api_key="ollama",
                model="qwen2.5:7b",
                max_retries=2,
                warmup_on_startup=True,
                extra_body={"keep_alive": "20m"},
            )
        },
    )
    return LLMClient(cfg, http_client=http_client)


@pytest.mark.asyncio
async def test_l3_drops_hallucinated_mdd_uris_e_llm_uri() -> None:
    """Spec §9.4: Mock L3 LLM tampering mdd:// paths -> assert E-LLM-URI unconditionally strips fakes."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["keep_alive"] == "20m"
        content = json.dumps(
            {
                "ipa": "たべる",
                "word_audio_uri": "mdd://legacy_jp/taberu_real.mp3",  # legitimate (whitelisted)
                "definitions": ["他下一. 吃；进食"],
                "examples": [
                    {
                        "text": "朝ごはんを食べる。",
                        "translation": "吃早饭。",
                        "audio_uri": "mdd://legacy_jp/HALLUCINATED_FAKE.mp3",  # tampered!
                    },
                    {
                        "text": "りんごを食べる。",
                        "translation": "吃苹果。",
                        "audio_uri": "mdd://legacy_jp/ex_taberu_real.mp3",  # legitimate!
                    },
                ],
            },
            ensure_ascii=False,
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    llm = _make_mock_llm_client(handler)
    parser = L3LlmParser(llm)
    source = DictionarySourceConfig(
        id="legacy_jp",
        lang="ja",
        tier="L3_LLM",
        raw_sqlite_path="unused.sqlite",
    )

    entry = await parser.parse(source, "食べる", MESSY_LEGACY_HTML)

    # Whitelisted URIs survive; hallucinated URI is unconditionally dropped
    assert entry.pronunciations[0].audio_uri == "mdd://legacy_jp/taberu_real.mp3"
    assert entry.examples[0].audio_uri is None
    assert entry.examples[1].audio_uri == "mdd://legacy_jp/ex_taberu_real.mp3"
    assert any(ErrorCode.E_LLM_URI in w for w in entry.warnings)
    assert entry.open_raw_html is False


@pytest.mark.asyncio
async def test_l3_retries_on_bad_json_and_recovers() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(request.content.decode("utf-8"))
        if calls == 1:
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "NOT VALID JSON AT ALL"}}]}
            )
        # Second attempt must include validation error feedback
        assert any("validation" in m["content"].lower() for m in body["messages"])
        good = json.dumps(
            {
                "ipa": "たべる",
                "word_audio_uri": "mdd://legacy_jp/taberu_real.mp3",
                "definitions": ["吃"],
                "examples": [],
            },
            ensure_ascii=False,
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": good}}]})

    llm = _make_mock_llm_client(handler)
    parser = L3LlmParser(llm)
    source = DictionarySourceConfig(
        id="legacy_jp", lang="ja", tier="L3_LLM", raw_sqlite_path="unused.sqlite"
    )
    entry = await parser.parse(source, "食べる", MESSY_LEGACY_HTML)

    assert calls == 2
    assert entry.definitions == ["吃"]
    assert entry.open_raw_html is False


@pytest.mark.asyncio
async def test_l3_exhausted_retries_degrades_and_opens_raw_html() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{broken json"}}]}
        )

    llm = _make_mock_llm_client(handler)
    parser = L3LlmParser(llm)
    source = DictionarySourceConfig(
        id="legacy_jp", lang="ja", tier="L3_LLM", raw_sqlite_path="unused.sqlite"
    )
    entry = await parser.parse(source, "食べる", MESSY_LEGACY_HTML)

    assert calls == 3  # 1 initial + 2 retries
    assert entry.open_raw_html is True
    assert any(ErrorCode.E_LLM_FMT in w for w in entry.warnings)
    assert len(entry.definitions) == 1
    assert "食べる" in entry.definitions[0]


@pytest.mark.asyncio
async def test_generate_examples_and_warmup(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("max_tokens") == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
        payload = json.dumps(
            {
                "examples": [
                    {"text": "She set a new record.", "translation": "她创造了新纪录。"},
                    {"text": "Please record the meeting.", "translation": "请录制会议。"},
                    {"text": "I bought a vinyl record.", "translation": "我买了一张黑胶唱片。"},
                ]
            },
            ensure_ascii=False,
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    llm = _make_mock_llm_client(handler)
    warmup = await llm.warmup_startup_providers()
    assert warmup == {"local_ollama": True}

    examples = await llm.generate_examples(
        headword="record", lang="en", context_hint="achievement"
    )
    assert len(examples) == 3
    assert all(e.source == "llm_generated" and e.audio_uri is None for e in examples)


@pytest.mark.asyncio
async def test_thinking_model_tags_prose_and_trailing_commas_cleaned() -> None:
    raw_thinking_reply = (
        "\ufeff<think>\nLet me think about {wrong: json} first...\n</think>\n"
        "Here are the 3 natural examples:\n"
        "```json\n"
        "{\n"
        '  "examples": [\n'
        '    {"text": "She broke the record.", "translation": "她打破了纪录。",},\n'
        '    {"text": "Keep a record of it.", "translation": "把它记录下来。"},\n'
        '    {"text": "This is a classic record.", "translation": "这是一张经典唱片。"},\n'
        "  ],\n"
        "}\n"
        "```\n"
        "<|im_end|>"
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": raw_thinking_reply}}]}
        )

    llm = _make_mock_llm_client(handler)
    examples = await llm.generate_examples(headword="record", lang="en")
    assert len(examples) == 3
    assert examples[0].text == "She broke the record."
    assert examples[0].translation == "她打破了纪录。"

    # Orphan closing </think> tag and <reasoning> tag cleaning
    orphan = 'draft thoughts {bad}\n</think>\u200b{"examples": [{"text": "Hi.", "translation": "你好。"}]}'
    assert json.loads(_strip_json_fences(orphan))["examples"][0]["text"] == "Hi."

    reasoning = '<reasoning>step 1</reasoning>Sure: {"examples": [{"text": "Ok.", "translation": "好。"}]} thanks!'
    assert json.loads(_strip_json_fences(reasoning))["examples"][0]["text"] == "Ok."


@pytest.mark.asyncio
async def test_llm_request_error_captures_upstream_http_and_timeout() -> None:
    def auth_error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"message": "Invalid API Key provided"}},
        )

    llm_auth = _make_mock_llm_client(auth_error_handler)
    with pytest.raises(LLMRequestError) as exc_info:
        await llm_auth.generate_examples(headword="record", lang="en")
    assert exc_info.value.status_code == 401
    assert exc_info.value.provider == "local_ollama"
    assert "Invalid API Key provided" in str(exc_info.value)

    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    llm_timeout = _make_mock_llm_client(timeout_handler)
    with pytest.raises(LLMRequestError) as timeout_info:
        await llm_timeout.generate_examples(headword="record", lang="en")
    assert timeout_info.value.is_timeout is True
