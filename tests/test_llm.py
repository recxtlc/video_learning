from video_learning import exams, llm


def test_strict_schema_closes_every_object_and_drops_range_keywords():
    s = llm.strict_schema(exams.exam_tool(["K1", "K2"])["input_schema"])
    item = s["properties"]["questions"]["items"]
    assert s["additionalProperties"] is False and item["additionalProperties"] is False
    assert set(item["required"]) == set(item["properties"])  # optional "section" becomes required
    assert "minItems" not in item["properties"]["options"]
    assert "minimum" not in item["properties"]["answer_index"]


def test_bedrock_backend(monkeypatch):
    monkeypatch.setenv("VIDEO_LEARNING_LLM", "bedrock")
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    client = llm.get_client()
    assert type(client).__name__ == "AnthropicBedrockMantle"
