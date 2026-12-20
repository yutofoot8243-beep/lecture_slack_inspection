"""bedrock モード (Amazon Bedrock の Converse API で、予備経路と同じ 2 段の判定) のテスト。

Bedrock のクライアントは偽物 (MagicMock) に差し替え、AWS には接続しない。
"""
import json
from unittest.mock import MagicMock

import pytest
import requests

from app_inspect.services.violation_detector import (
    BEDROCK_RETRY_TEMPERATURE,
    BEDROCK_TEMPERATURE,
    ViolationDetector,
    _DECISION_TEXT_PLACEHOLDER,
)

MODEL_ID = "amazon.nova-lite-v1:0"


@pytest.fixture
def articles_file(tmp_path):
    data = {
        "articles": [
            {"id": "11-v", "article": "第11条(v)", "content": "宗教・マルチ商法等の勧誘行為", "category": "勧誘行為"},
            {"id": "11-xiii", "article": "第11条(xiii)", "content": "外部コミュニティへの勧誘や宣伝広告", "category": "宣伝・勧誘"},
            {"id": "11-xvi", "article": "第11条(xvi)", "content": "その他不適切な行為", "category": "不適切行為"},
            {"id": "reg-3", "article": "共通規程第3条", "content": "アカウントの不正貸与", "category": "不正アクセス"},
        ]
    }
    path = tmp_path / "articles.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


@pytest.fixture
def openai_client():
    client = MagicMock()
    client.api_key = "sk-test"
    return client


def _tool_response(name: str, answer: dict) -> dict:
    """Converse API の応答 (ツールを呼んだ形)"""
    return {
        "output": {"message": {"role": "assistant", "content": [
            {"toolUse": {"toolUseId": "t1", "name": name, "input": answer}},
        ]}},
        "stopReason": "tool_use",
        "usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120},
        "metrics": {"latencyMs": 300},
    }


def _prompt_text(kwargs) -> str:
    """converse に渡したプロンプトの文を全部つなげる (キャッシュの区切りで分かれていても)"""
    return "".join(b.get("text", "") for b in kwargs["messages"][0]["content"])


def _detector(articles_file, openai_client, bedrock_client, mode="bedrock"):
    return ViolationDetector(
        openai_client=openai_client,
        judge_model=MODEL_ID,
        articles_path=articles_file,
        detection_mode=mode,
        bedrock_client=bedrock_client,
    )


@pytest.mark.parametrize("model", ["amazon.nova-lite-v1:0", "apac.amazon.nova-lite-v1:0", "us.amazon.nova-micro-v1:0"])
def test_auto_mode_resolves_bedrock_for_nova(monkeypatch, articles_file, openai_client, model):
    monkeypatch.delenv("DETECTION_MODE", raising=False)
    det = ViolationDetector(openai_client=openai_client, judge_model=model, articles_path=articles_file)
    assert det.detection_mode == "bedrock"


def test_explicit_bedrock_mode(monkeypatch, articles_file, openai_client):
    monkeypatch.setenv("DETECTION_MODE", " BEDROCK ")
    det = ViolationDetector(openai_client=openai_client, judge_model=MODEL_ID, articles_path=articles_file)
    assert det.detection_mode == "bedrock"


# warn → 2 段目で条文を選ぶ。OpenAI と Decisions API は呼ばない。ツールを toolChoice で呼ばせ、temperature は 0
def test_bedrock_warn_pipeline(mocker, articles_file, openai_client):
    post = mocker.patch.object(requests, "post")
    bedrock = MagicMock()
    bedrock.converse.side_effect = [
        _tool_response("warn_decision_cands", {
            "decision": "warn", "candidates": ["11-xiii", "11-v", "11-xvi"], "reason": "外部グループへの勧誘"}),
        _tool_response("article_choice", {"article_id": "11-xiii", "reason": "WhatsApp への勧誘"}),
    ]

    result = _detector(articles_file, openai_client, bedrock).detect("Join my WhatsApp group!")

    post.assert_not_called()
    openai_client.chat.completions.create.assert_not_called()
    assert bedrock.converse.call_count == 2
    assert result.is_violation is True
    assert result.method == "Bedrock"
    assert result.article_id == "11-xiii"
    assert result.category == "宣伝・勧誘"
    assert "[bedrock] WhatsApp への勧誘" in result.reason

    first = bedrock.converse.call_args_list[0].kwargs
    assert first["modelId"] == MODEL_ID
    assert first["inferenceConfig"]["temperature"] == BEDROCK_TEMPERATURE == 0.0
    prompt = _prompt_text(first)
    assert "Join my WhatsApp group!" in prompt
    assert _DECISION_TEXT_PLACEHOLDER not in prompt
    tool = first["toolConfig"]["tools"][0]["toolSpec"]
    assert first["toolConfig"]["toolChoice"] == {"tool": {"name": tool["name"]}}
    schema = tool["inputSchema"]["json"]
    # Nova は最上位に type・properties・required しか書けない
    assert set(schema) <= {"type", "properties", "required"}
    assert schema["properties"]["decision"]["enum"] == ["warn", "safe"]

    second = bedrock.converse.call_args_list[1].kwargs
    choice_schema = second["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert choice_schema["properties"]["article_id"]["enum"] == ["11-xiii", "11-v", "11-xvi"]


def test_bedrock_safe_skips_stage2(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.return_value = _tool_response("warn_decision_cands", {
        "decision": "safe", "candidates": ["11-xiii", "11-v", "11-xvi"], "reason": "自己紹介"})

    result = _detector(articles_file, openai_client, bedrock).detect("Hello, I'm from Kenya.")

    assert bedrock.converse.call_count == 1
    assert result.is_violation is False
    assert result.article_id is None
    assert result.method == "Bedrock"
    assert result.reason == "[bedrock] 自己紹介"


# 考えてから決めさせる: 行為の要約・当てはまる方針・候補・理由を書いてから decision (プロパティの順序もこの順)。
# 出力の指示は bedrock 用のファイルを使い、予備経路 (luna) の「decision を最初に書く」指示は使わない
def test_bedrock_schema_puts_decision_last(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.return_value = _tool_response("warn_decision_cands", {
        "act": "自己紹介をしている", "policy": "警告しない: 自己紹介", "candidates": ["11-xvi"],
        "reason": "自己紹介", "decision": "safe"})

    result = _detector(articles_file, openai_client, bedrock).detect("Hello, I'm from Kenya.")

    kwargs = bedrock.converse.call_args.kwargs
    schema = kwargs["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert list(schema["properties"]) == ["act", "policy", "candidates", "reason", "decision"]
    assert schema["required"] == ["act", "policy", "candidates", "reason", "decision"]
    prompt = _prompt_text(kwargs)
    assert "decision は最後に" in prompt
    assert "decision を最初に書く" not in prompt
    # 投稿者自身の行為で決める判断の例 (bedrock だけ)
    assert "## 判断の例" in prompt
    assert result.is_violation is False
    assert result.reason == "[bedrock] 自己紹介 (方針: 警告しない: 自己紹介)"


# プロンプトキャッシュ: 投稿の欄より前 (方針・条文) → キャッシュの区切り → 投稿の欄以降、の順に渡す。
# 前半は投稿が違っても同じ文 (同じでなければキャッシュが当たらない)
def test_bedrock_prompt_cache_prefix_is_shared(monkeypatch, articles_file, openai_client):
    monkeypatch.delenv("BEDROCK_PROMPT_CACHE", raising=False)
    bedrock = MagicMock()
    bedrock.converse.return_value = _tool_response("warn_decision_cands", {
        "act": "挨拶", "policy": "該当なし", "candidates": [], "reason": "雑談", "decision": "safe"})
    det = _detector(articles_file, openai_client, bedrock)

    det.detect("Hello from Kenya")
    det.detect("こんにちは、東京から参加しています")

    first, second = (c.kwargs["messages"][0]["content"] for c in bedrock.converse.call_args_list)
    for content, post in ((first, "Hello from Kenya"), (second, "こんにちは、東京から参加しています")):
        assert len(content) == 3
        assert content[1] == {"cachePoint": {"type": "default"}}
        assert post not in content[0]["text"]
        assert post in content[2]["text"]
        assert content[2]["text"].startswith("## 投稿内容")
        assert _DECISION_TEXT_PLACEHOLDER not in content[2]["text"]
        assert "## 運営の判断方針" in content[0]["text"]
        # 並び順は変えない: 投稿の欄のあとに、条文の選び方・判断の例・出力の指示
        assert "## 判断の例" not in content[0]["text"]
        assert content[2]["text"].index(post) < content[2]["text"].index("## 判断の例")
    assert first[0]["text"] == second[0]["text"]


# BEDROCK_PROMPT_CACHE=false ならキャッシュの区切りを入れず、これまでどおり 1 つの文で渡す
def test_bedrock_prompt_cache_disabled(monkeypatch, articles_file, openai_client):
    monkeypatch.setenv("BEDROCK_PROMPT_CACHE", "false")
    bedrock = MagicMock()
    bedrock.converse.return_value = _tool_response("warn_decision_cands", {
        "act": "挨拶", "policy": "該当なし", "candidates": [], "reason": "雑談", "decision": "safe"})

    _detector(articles_file, openai_client, bedrock).detect("Hello from Kenya")

    content = bedrock.converse.call_args.kwargs["messages"][0]["content"]
    assert len(content) == 1
    assert "Hello from Kenya" in content[0]["text"]
    assert "## 判断の例" in content[0]["text"]


# 予備経路 (luna) の出力の形は変えない (decision が先頭、act・policy は無い)
def test_luna_schema_unchanged(articles_file, openai_client):
    resp = MagicMock()
    resp.choices = [MagicMock()]
    resp.choices[0].message.content = json.dumps({"decision": "safe", "candidates": [], "reason": "雑談"})
    openai_client.chat.completions.create.return_value = resp

    det = ViolationDetector(openai_client=openai_client, judge_model="gpt-6-luna",
                            articles_path=articles_file, detection_mode="luna")
    det.detect("hello")

    kwargs = openai_client.chat.completions.create.call_args.kwargs
    schema = kwargs["response_format"]["json_schema"]["schema"]
    assert list(schema["properties"]) == ["decision", "candidates", "reason"]
    assert "decision を最初に書く" in kwargs["messages"][0]["content"]
    assert "## 判断の例" not in kwargs["messages"][0]["content"]


# warn/safe 以外の値は、黙って safe にせず判定の失敗にする (評価で取りこぼしと分けて数えられるように)
def test_bedrock_invalid_decision_is_error(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.return_value = _tool_response("warn_decision_cands", {
        "decision": "maybe", "candidates": [], "reason": "?"})

    result = _detector(articles_file, openai_client, bedrock).detect("text")

    assert result.is_violation is False
    assert result.reason.startswith("LLM判定エラー")


def test_bedrock_no_tool_use_is_error(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.return_value = {
        "output": {"message": {"role": "assistant", "content": [{"text": "I think it is fine."}]}},
        "stopReason": "end_turn",
    }

    result = _detector(articles_file, openai_client, bedrock).detect("text")

    assert result.is_violation is False
    assert result.reason.startswith("LLM判定エラー")
    assert "end_turn" in result.reason


def test_bedrock_client_exception_is_error(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.side_effect = RuntimeError("ThrottlingException")

    result = _detector(articles_file, openai_client, bedrock).detect("text")

    assert result.is_violation is False
    assert result.reason.startswith("LLM判定エラー")
    assert "ThrottlingException" in result.reason


def _model_error():
    from botocore.exceptions import ClientError
    return ClientError(
        {"Error": {"Code": "ModelErrorException", "Message": "Model produced invalid sequence as part of ToolUse."}},
        "Converse")


# ModelErrorException (ツールの入力が不正な並び) のときだけ、temperature を上げて 1 回呼び直す
def test_bedrock_model_error_retried_with_higher_temperature(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.side_effect = [
        _model_error(),
        _tool_response("warn_decision_cands", {"decision": "safe", "candidates": [], "reason": "雑談"}),
    ]

    result = _detector(articles_file, openai_client, bedrock).detect("text")

    assert result.is_violation is False
    assert not result.reason.startswith("LLM判定エラー")
    temps = [c.kwargs["inferenceConfig"]["temperature"] for c in bedrock.converse.call_args_list]
    assert temps == [BEDROCK_TEMPERATURE, BEDROCK_RETRY_TEMPERATURE]
    assert BEDROCK_RETRY_TEMPERATURE > BEDROCK_TEMPERATURE


# 呼び直しても ModelErrorException なら判定の失敗 (呼び直しは 1 回だけ)
def test_bedrock_model_error_twice_is_error(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.side_effect = [_model_error(), _model_error()]

    result = _detector(articles_file, openai_client, bedrock).detect("text")

    assert bedrock.converse.call_count == 2
    assert result.reason.startswith("LLM判定エラー")
    assert "ModelErrorException" in result.reason


# ModelErrorException 以外 (スロットリングなど) はここでは呼び直さない
def test_bedrock_other_client_error_not_retried(articles_file, openai_client):
    from botocore.exceptions import ClientError
    bedrock = MagicMock()
    bedrock.converse.side_effect = ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "Converse")

    result = _detector(articles_file, openai_client, bedrock).detect("text")

    assert bedrock.converse.call_count == 1
    assert result.reason.startswith("LLM判定エラー")


# 2 段目で候補に無い条文を返したら、候補の先頭を使う (予備経路と同じ扱い)
def test_bedrock_stage2_out_of_candidates_falls_back_to_first(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.side_effect = [
        _tool_response("warn_decision_cands", {
            "decision": "warn", "candidates": ["11-v", "11-xiii"], "reason": "ネットワークビジネスの勧誘"}),
        _tool_response("article_choice", {"article_id": "not-an-article", "reason": "x"}),
    ]

    result = _detector(articles_file, openai_client, bedrock).detect("Earn money with our MLM!")

    assert result.is_violation is True
    assert result.article_id == "11-v"
    assert "ネットワークビジネスの勧誘" in result.reason


# 候補に条文一覧に無い ID や重複があれば除く。全部無効なら 11-xvi
def test_bedrock_candidate_sanitization(articles_file, openai_client):
    bedrock = MagicMock()
    bedrock.converse.side_effect = [
        _tool_response("warn_decision_cands", {
            "decision": "warn", "candidates": ["bogus", "bogus"], "reason": "不適切"}),
        _tool_response("article_choice", {"article_id": "11-xvi", "reason": "不適切な投稿"}),
    ]

    result = _detector(articles_file, openai_client, bedrock).detect("text")

    choice_schema = bedrock.converse.call_args_list[1].kwargs["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert choice_schema["properties"]["article_id"]["enum"] == ["11-xvi"]
    assert result.article_id == "11-xvi"


# クライアントを渡さなければ boto3 から作る (BEDROCK_REGION があればその地域)
def test_bedrock_client_created_lazily(mocker, monkeypatch, articles_file, openai_client):
    monkeypatch.setenv("BEDROCK_REGION", "ap-northeast-1")
    fake = MagicMock()
    fake.converse.return_value = _tool_response("warn_decision_cands", {
        "decision": "safe", "candidates": [], "reason": "雑談"})
    make = mocker.patch("boto3.client", return_value=fake)

    det = _detector(articles_file, openai_client, None)
    make.assert_not_called()
    det.detect("text")

    make.assert_called_once()
    assert make.call_args.args[0] == "bedrock-runtime"
    assert make.call_args.kwargs["region_name"] == "ap-northeast-1"
