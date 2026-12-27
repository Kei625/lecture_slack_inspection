"""評価の Bedrock 接続（evals/promptfoo/harness.py と provider.py）のテスト。API は呼ばない"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

EVALS = Path(__file__).resolve().parents[2] / "evals" / "promptfoo"
if str(EVALS) not in sys.path:
    sys.path.insert(0, str(EVALS))

import harness  # noqa: E402
import provider  # noqa: E402

NOVA_LITE = "apac.amazon.nova-lite-v1:0"
CONFIG = {"config": {"provider": "bedrock", "mode": "luna"}}


def _error(code):
    return ClientError({"Error": {"Code": code, "Message": "test"}}, "Converse")


def _response(content='{"decision": "safe", "candidates": [], "reason": "挨拶"}'):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=100),
    )


@pytest.fixture
def bedrock(mocker, monkeypatch):
    """Bedrock の chat.completions.create の代わり。待ち時間は記録だけする"""
    create = mocker.Mock(return_value=_response())
    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(harness, "BedrockChatClient", lambda: fake)
    monkeypatch.setattr(harness, "_bedrock_client", None)
    monkeypatch.setattr(harness, "install_patches", lambda prompts_from_head=False: None)
    waits = []
    monkeypatch.setattr(harness, "time", SimpleNamespace(time=harness.time.time, sleep=waits.append))
    return SimpleNamespace(create=create, waits=waits)


def test_bedrock_provider_judges_without_openai_key(bedrock, monkeypatch):
    monkeypatch.setattr(harness, "load_api_key", lambda: pytest.fail("OpenAI のキーを読んだ"))

    resp = provider.call_api("架空の投稿", CONFIG, {})

    assert resp["output"]["error"] is None
    assert resp["output"]["is_violation"] is False
    assert bedrock.create.call_args.kwargs["model"] == NOVA_LITE
    assert resp["tokenUsage"]["total"] == 1100
    assert resp["cost"] == pytest.approx((1000 * 0.072 + 100 * 0.288) / 1e6)


def test_throttling_is_retried_with_backoff(bedrock):
    bedrock.create.side_effect = [_error("ThrottlingException"), _error("ThrottlingException"), _response()]

    result = harness.detect("架空の投稿", mode="luna", provider="bedrock")

    assert result["error"] is None
    assert result["attempts"] == 1
    assert bedrock.waits == [2, 4]


def test_exhausted_throttling_is_a_failure_not_a_safe_judgement(bedrock):
    bedrock.create.side_effect = _error("ThrottlingException")

    result = harness.detect("架空の投稿", mode="luna", provider="bedrock", retries=0)

    assert result["is_violation"] is None
    assert result["error"].startswith(harness.ERROR_PREFIX)
    assert bedrock.waits == [2, 4, 8, 16]
    assert bedrock.create.call_count == 5


def test_other_errors_are_not_backed_off(bedrock):
    bedrock.create.side_effect = _error("AccessDeniedException")

    result = harness.detect("架空の投稿", mode="luna", provider="bedrock", retries=0)

    assert result["is_violation"] is None
    assert bedrock.waits == []
    assert bedrock.create.call_count == 1


@pytest.mark.parametrize("mode", ["decisions", "llm_score"])
def test_bedrock_rejects_unsupported_mode(bedrock, mode):
    with pytest.raises(ValueError, match="mode"):
        harness.detect("架空の投稿", mode=mode, provider="bedrock")
    bedrock.create.assert_not_called()


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="provider"):
        harness.detect("架空の投稿", mode="luna", provider="unknown")


def test_openai_stays_the_default_provider(mocker, monkeypatch):
    create = mocker.Mock(return_value=_response())
    client = SimpleNamespace(api_key="dummy", chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(harness, "get_client", lambda prompts_from_head=False: harness.RecordingClient(client))
    monkeypatch.setattr(harness, "get_bedrock_client", lambda *_: pytest.fail("Bedrock を使った"))

    provider.call_api("架空の投稿", {"config": {"mode": "luna"}}, {})

    assert create.call_args.kwargs["model"] == "gpt-6-luna"


def test_bedrock_config_differs_only_in_provider():
    """データと合否の条件が OpenAI 用の設定とずれないようにする"""
    marker = "# 投稿の本文をそのままプロバイダーに渡す"
    base, bedrock_config = (
        (EVALS / name).read_text(encoding="utf-8").split(marker)[1]
        for name in ("promptfooconfig.yml", "promptfooconfig.bedrock.yml")
    )
    assert bedrock_config == base
