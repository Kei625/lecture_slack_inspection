"""Bedrock Converse adapter for the detector's JSON-schema chat calls."""

import json
import os
from types import SimpleNamespace

import boto3
from botocore.config import Config


class BedrockChatClient:
    def __init__(self, runtime_client=None, *, region_name: str | None = None):
        if runtime_client is None:
            region = region_name or os.getenv("BEDROCK_REGION") or os.getenv("AWS_REGION") or None
            runtime_client = boto3.client(
                "bedrock-runtime",
                region_name=region,
                config=Config(
                    connect_timeout=3,
                    read_timeout=10,
                    retries={"total_max_attempts": 1},
                ),
            )
        self.chat = SimpleNamespace(completions=_Completions(runtime_client))


class _Completions:
    def __init__(self, runtime_client):
        self._runtime_client = runtime_client

    def create(
        self,
        *,
        model: str,
        messages: list[dict],
        response_format: dict,
        max_tokens: int = 512,
    ) -> SimpleNamespace:
        if not isinstance(response_format, dict) or response_format.get("type") != "json_schema":
            raise ValueError("Bedrock chat requires a json_schema response format")

        json_schema = response_format["json_schema"]
        name = json_schema["name"]
        schema = json_schema["schema"]
        tool_schema = _nova_tool_schema(schema)

        conversation = []
        for message in messages:
            role, content = message.get("role"), message.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                raise ValueError("Bedrock chat requires text messages with user or assistant roles")
            conversation.append({"role": role, "content": [{"text": content}]})

        response = self._runtime_client.converse(
            modelId=model,
            messages=conversation,
            inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
            toolConfig={
                "tools": [{"toolSpec": {"name": name, "inputSchema": {"json": tool_schema}}}],
                "toolChoice": {"tool": {"name": name}},
            },
        )

        if response.get("stopReason") != "tool_use":
            raise ValueError("Bedrock did not stop with a tool call")
        content = response.get("output", {}).get("message", {}).get("content", [])
        tools = [block["toolUse"] for block in content if "toolUse" in block]
        if len(tools) != 1 or tools[0].get("name") != name:
            raise ValueError("Bedrock did not return exactly one matching tool call")

        result = tools[0].get("input")
        _validate_tool_input(result, schema)
        usage = response["usage"]
        message = SimpleNamespace(content=json.dumps(result, ensure_ascii=False))
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)],
            usage=SimpleNamespace(
                prompt_tokens=usage["inputTokens"],
                completion_tokens=usage["outputTokens"],
            ),
        )


def _is_string_schema(schema: dict) -> bool:
    return schema.get("type") == "string" and schema.keys() <= {"type", "enum"}


def _nova_tool_schema(schema: dict) -> dict:
    """Nova accepts a subset of JSON Schema at the tool's top level."""
    allowed_keys = {"type", "properties", "required", "additionalProperties"}
    if schema.get("type") != "object" or schema.keys() - allowed_keys:
        raise ValueError("Unsupported Bedrock chat response schema")

    properties = schema["properties"]
    for field in properties.values():
        if _is_string_schema(field):
            continue
        if (
            field.get("type") != "array"
            or field.keys() != {"type", "items"}
            or not _is_string_schema(field["items"])
        ):
            raise ValueError("Bedrock chat response fields must be strings or arrays of strings")

    return {"type": "object", "properties": properties, "required": schema.get("required", [])}


def _matches_string(value, schema: dict) -> bool:
    return isinstance(value, str) and ("enum" not in schema or value in schema["enum"])


def _validate_tool_input(result, schema: dict) -> None:
    if not isinstance(result, dict) or set(schema.get("required", [])) - result.keys():
        raise ValueError("Bedrock tool input must be an object with all required fields")

    properties = schema["properties"]
    if schema.get("additionalProperties") is False and result.keys() - properties.keys():
        raise ValueError("Bedrock tool input contains unexpected fields")

    for name in result.keys() & properties.keys():
        value, field = result[name], properties[name]
        if field["type"] == "array":
            valid = isinstance(value, list) and all(_matches_string(item, field["items"]) for item in value)
        else:
            valid = _matches_string(value, field)
        if not valid:
            raise ValueError(f"Bedrock tool input does not match the schema for {name}")
