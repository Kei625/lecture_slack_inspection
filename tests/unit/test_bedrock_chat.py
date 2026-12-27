import json

import pytest

from app_inspect.services.violation_detector import ViolationDetector
from common.bedrock_chat import BedrockChatClient


MODEL = "apac.amazon.nova-lite-v1:0"
DECISION_TOOL = "warn_decision_cands"
ARTICLE_TOOL = "article_choice"
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": DECISION_TOOL,
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "decision": {"type": "string", "enum": ["warn", "safe"]},
                "candidates": {"type": "array", "items": {"type": "string", "enum": ["11-v", "11-xvi"]}},
                "reason": {"type": "string"},
            },
            "required": ["decision", "candidates", "reason"],
            "additionalProperties": False,
        },
    },
}


def _tool_response(name, result):
    tool = {"toolUse": {"name": name, "input": result, "toolUseId": "tool-1"}}
    return {
        "stopReason": "tool_use",
        "output": {"message": {"role": "assistant", "content": [tool]}},
        "usage": {"inputTokens": 125, "outputTokens": 32, "totalTokens": 157},
    }


def _create(runtime, **kwargs):
    return BedrockChatClient(runtime_client=runtime).chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "テスト投稿"}],
        response_format=RESPONSE_FORMAT,
        **kwargs,
    )


def test_convert_chat_call_and_response(mocker):
    result = {"decision": "warn", "candidates": ["11-v"], "reason": "外部への勧誘"}
    runtime = mocker.Mock()
    runtime.converse.return_value = _tool_response(DECISION_TOOL, result)

    response = _create(runtime, max_tokens=50)

    schema = RESPONSE_FORMAT["json_schema"]["schema"]
    runtime.converse.assert_called_once_with(
        modelId=MODEL,
        messages=[{"role": "user", "content": [{"text": "テスト投稿"}]}],
        inferenceConfig={"maxTokens": 50, "temperature": 0},
        toolConfig={
            "tools": [{"toolSpec": {
                "name": DECISION_TOOL,
                "inputSchema": {"json": {key: schema[key] for key in ("type", "properties", "required")}},
            }}],
            "toolChoice": {"tool": {"name": DECISION_TOOL}},
        },
    )
    assert json.loads(response.choices[0].message.content) == result
    assert response.usage.prompt_tokens == 125
    assert response.usage.completion_tokens == 32


@pytest.mark.parametrize(
    ("explicit_region", "bedrock_region", "aws_region", "expected_region"),
    [
        ("us-east-1", "ap-northeast-1", "ap-northeast-2", "us-east-1"),
        (None, "ap-northeast-1", "ap-northeast-2", "ap-northeast-1"),
        (None, "", "ap-northeast-2", "ap-northeast-2"),
        (None, "", "", None),
    ],
)
def test_runtime_client_configuration(
    mocker, monkeypatch, explicit_region, bedrock_region, aws_region, expected_region
):
    client_factory = mocker.patch("common.bedrock_chat.boto3.client")
    monkeypatch.setenv("BEDROCK_REGION", bedrock_region)
    monkeypatch.setenv("AWS_REGION", aws_region)

    BedrockChatClient(region_name=explicit_region)

    args, kwargs = client_factory.call_args
    assert args == ("bedrock-runtime",)
    assert kwargs["region_name"] == expected_region
    assert kwargs["config"].connect_timeout == 3
    assert kwargs["config"].read_timeout == 10
    assert kwargs["config"].retries == {"total_max_attempts": 1}


def test_rejects_unsupported_response_format_before_invoking_bedrock(mocker):
    runtime = mocker.Mock()
    client = BedrockChatClient(runtime_client=runtime)

    with pytest.raises(ValueError, match="json_schema"):
        client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": "架空の投稿"}],
            response_format={"type": "json_object"},
        )

    runtime.converse.assert_not_called()


@pytest.mark.parametrize(
    ("stop_reason", "tool_names"),
    [
        ("max_tokens", [DECISION_TOOL]),
        ("tool_use", []),
        ("tool_use", [ARTICLE_TOOL]),
        ("tool_use", [DECISION_TOOL, DECISION_TOOL]),
    ],
)
def test_rejects_incomplete_or_unexpected_tool_call(mocker, stop_reason, tool_names):
    result = {"decision": "safe", "candidates": [], "reason": "挨拶"}
    runtime = mocker.Mock()
    response = _tool_response(DECISION_TOOL, result)
    response["stopReason"] = stop_reason
    response["output"]["message"]["content"] = [
        {"toolUse": {"name": name, "input": result}} for name in tool_names
    ]
    runtime.converse.return_value = response

    with pytest.raises(ValueError, match="tool call"):
        _create(runtime)


@pytest.mark.parametrize(
    "result",
    [
        [],
        {"decision": "safe", "candidates": []},
        {"decision": "unknown", "candidates": [], "reason": "判定"},
        {"decision": "safe", "candidates": "11-v", "reason": "判定"},
        {"decision": "warn", "candidates": ["unknown"], "reason": "判定"},
        {"decision": "safe", "candidates": [], "reason": 0},
        {"decision": "safe", "candidates": [], "reason": "判定", "unexpected": True},
    ],
)
def test_rejects_input_outside_response_schema(mocker, result):
    runtime = mocker.Mock()
    runtime.converse.return_value = _tool_response(DECISION_TOOL, result)

    with pytest.raises(ValueError, match="Bedrock tool input"):
        _create(runtime)


@pytest.mark.parametrize(
    ("decision", "candidates", "article_id", "expected_calls", "expected_article"),
    [
        ("safe", [], None, 1, None),
        ("warn", ["11-v", "11-xvi"], "11-xvi", 2, "11-xvi"),
        ("warn", ["11-v", "11-xvi"], "unknown", 2, "11-v"),
    ],
)
def test_luna_pipeline_with_bedrock(mocker, decision, candidates, article_id, expected_calls, expected_article):
    runtime = mocker.Mock()
    runtime.converse.side_effect = [
        _tool_response(DECISION_TOOL, {"decision": decision, "candidates": candidates, "reason": "初段"}),
        _tool_response(ARTICLE_TOOL, {"article_id": article_id, "reason": "条文選択"}),
    ]
    detector = ViolationDetector(BedrockChatClient(runtime_client=runtime), MODEL, detection_mode="luna")

    result = detector.detect("架空の投稿")

    assert result.is_violation is (decision == "warn")
    assert result.article_id == expected_article
    assert runtime.converse.call_count == expected_calls
    assert runtime.converse.call_args_list[0].kwargs["inferenceConfig"]["maxTokens"] == 512


def test_luna_reports_invalid_first_bedrock_response_as_an_error(mocker):
    runtime = mocker.Mock()
    runtime.converse.return_value = _tool_response(DECISION_TOOL, {"candidates": [], "reason": "判定"})
    detector = ViolationDetector(BedrockChatClient(runtime_client=runtime), MODEL, detection_mode="luna")

    result = detector.detect("架空の投稿")

    assert result.reason.startswith("LLM判定エラー")
    assert result.confidence == 0.0
    assert runtime.converse.call_count == 1
