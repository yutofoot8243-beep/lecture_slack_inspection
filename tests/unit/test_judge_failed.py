"""判定できなかったときの扱い (任意要件 O-4・docs/requirements/issues.md の ISS-01) のテスト。

判定の失敗 (LLM の呼び出しの例外・答えの形の誤り) は、これまで「違反なし」と同じに扱われ、記録も通知も残らなかった。
今は judge_failed を立て、運営のチャンネルに「判定できなかった」と知らせる。編集のときは、記録の状態を変えない。
Bedrock・Slack・Notion は偽物に差し替え、外には接続しない。
"""
import json
from unittest.mock import MagicMock

import pytest

from app_inspect.services.inspection_flow import handle_edited_message, handle_new_message
from app_inspect.services.models import InspectEvent, ModerationResult, normalize_result
from app_inspect.services.moderation import run_moderation
from app_inspect.services.violation_detector import JUDGE_ERROR_PREFIX, ViolationDetector
from common.notion_client import NotionClient
from common.observability import build_context


@pytest.fixture
def articles_file(tmp_path):
    data = {"articles": [
        {"id": "11-xiii", "article": "第11条(xiii)", "content": "外部コミュニティへの勧誘や宣伝広告", "category": "宣伝・勧誘"},
        {"id": "11-xvi", "article": "第11条(xvi)", "content": "その他不適切な行為", "category": "不適切行為"},
    ]}
    path = tmp_path / "articles.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _bedrock_detector(articles_file, bedrock_client):
    return ViolationDetector(
        openai_client=None,
        judge_model="apac.amazon.nova-lite-v1:0",
        articles_path=articles_file,
        detection_mode="bedrock",
        bedrock_client=bedrock_client,
    )


def _tool_response(name: str, answer: dict) -> dict:
    return {
        "output": {"message": {"role": "assistant", "content": [
            {"toolUse": {"toolUseId": "t1", "name": name, "input": answer}},
        ]}},
        "stopReason": "tool_use",
        "usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120},
    }


# --- 検出器: 失敗に印を付ける -------------------------------------------------

def test_detector_exception_sets_judge_failed(articles_file):
    bedrock = MagicMock()
    bedrock.converse.side_effect = RuntimeError("ThrottlingException")

    result = _bedrock_detector(articles_file, bedrock).detect("text")

    assert result.is_violation is False
    assert result.judge_failed is True
    assert result.reason.startswith(JUDGE_ERROR_PREFIX)


def test_detector_invalid_answer_sets_judge_failed(articles_file):
    bedrock = MagicMock()
    bedrock.converse.return_value = _tool_response("warn_decision_cands", {
        "decision": "maybe", "candidates": [], "reason": "?"})

    result = _bedrock_detector(articles_file, bedrock).detect("text")

    assert result.judge_failed is True


def test_detector_safe_is_not_judge_failed(articles_file):
    bedrock = MagicMock()
    bedrock.converse.return_value = _tool_response("warn_decision_cands", {
        "act": "挨拶している", "policy": "雑談は警告しない", "candidates": ["11-xvi", "11-xiii", "11-xvi"],
        "reason": "挨拶", "decision": "safe"})

    result = _bedrock_detector(articles_file, bedrock).detect("こんにちは")

    assert result.is_violation is False
    assert result.judge_failed is False


def test_llm_score_exception_sets_judge_failed(articles_file):
    client = MagicMock()
    client.chat.completions.create.side_effect = RuntimeError("OpenAI API error")
    detector = ViolationDetector(openai_client=client, judge_model="gpt-4o-mini",
                                 articles_path=articles_file, detection_mode="llm_score")

    assert detector.detect("text").judge_failed is True


# --- run_moderation・normalize_result ---------------------------------------

def test_run_moderation_passes_judge_failed(mocker):
    detector = mocker.patch("app_inspect.services.moderation.ViolationDetector").return_value
    detector.detect.return_value = MagicMock(
        is_violation=False, confidence=0.0, category=None, reason=f"{JUDGE_ERROR_PREFIX}: boom",
        article_id=None, method="Bedrock", judge_failed=True)

    result = run_moderation(None, "apac.amazon.nova-lite-v1:0", "text")

    assert result.judge_failed is True
    assert result.is_violation is False


def test_run_moderation_detector_crash_is_judge_failed(mocker):
    mocker.patch("app_inspect.services.moderation.ViolationDetector").return_value.detect.side_effect = RuntimeError("crash")

    result = run_moderation(None, "apac.amazon.nova-lite-v1:0", "text")

    assert result.judge_failed is True
    assert result.rationale.startswith(JUDGE_ERROR_PREFIX)


def test_normalize_result_violation_is_never_judge_failed():
    assert normalize_result({"is_violation": True, "judge_failed": True}).judge_failed is False
    assert normalize_result({"is_violation": False}).judge_failed is False


# --- 新しい投稿: 運営に知らせ、Notion には記録しない ------------------------------

def _event(kind="new_message"):
    return InspectEvent(kind=kind, team_id="T1", channel_id="C_ORIGIN", user_id="U1",
                        message_ts="1700000000.000100", text="判定できない投稿", previous_text="前の文")


def _failed():
    return ModerationResult(is_violation=False, severity="low", categories=[],
                            rationale=f"{JUDGE_ERROR_PREFIX}: ThrottlingException", recommended_reply="",
                            judge_failed=True)


def _slack():
    slack = MagicMock()
    slack.chat_getPermalink.return_value = {"permalink": "https://example.slack.com/archives/C_ORIGIN/p1"}
    slack.chat_postMessage.return_value = {"ok": True, "ts": "1700000001.000000"}
    return slack


def test_new_message_judge_failed_notifies_admin(mock_config, mocker):
    metric = mocker.patch("app_inspect.services.inspection_flow.emit_metric")
    slack, notion = _slack(), MagicMock(spec=NotionClient)

    resp = handle_new_message(context=build_context({}, None, "app_inspect"), cfg=mock_config,
                              inspect_event=_event(), slack_client=slack, notion=notion,
                              moderate_text=lambda _t: _failed())

    assert resp == {"statusCode": 200, "body": "judge_failed"}
    slack.chat_postMessage.assert_called_once()
    kwargs = slack.chat_postMessage.call_args.kwargs
    assert kwargs["channel"] == "C_ADMIN"
    assert "判定できなかった" in kwargs["text"]
    assert "https://example.slack.com/archives/C_ORIGIN/p1" in kwargs["text"]
    assert "ThrottlingException" in kwargs["text"]
    notion.create_violation_log.assert_not_called()
    metric.assert_any_call(mocker.ANY, "JudgeFailed", 1)


def test_new_message_judge_failed_without_permalink_still_notifies(mock_config):
    slack, notion = _slack(), MagicMock(spec=NotionClient)
    slack.chat_getPermalink.side_effect = RuntimeError("slack down")

    resp = handle_new_message(context=build_context({}, None, "app_inspect"), cfg=mock_config,
                              inspect_event=_event(), slack_client=slack, notion=notion,
                              moderate_text=lambda _t: _failed())

    assert resp["body"] == "judge_failed"
    slack.chat_postMessage.assert_called_once()


def test_new_message_judge_failed_alert_error_is_handled(mock_config):
    slack, notion = _slack(), MagicMock(spec=NotionClient)
    slack.chat_postMessage.side_effect = RuntimeError("post failed")

    resp = handle_new_message(context=build_context({}, None, "app_inspect"), cfg=mock_config,
                              inspect_event=_event(), slack_client=slack, notion=notion,
                              moderate_text=lambda _t: _failed())

    assert resp == {"statusCode": 200, "body": "error_handled"}


def test_new_message_safe_does_not_notify(mock_config):
    slack, notion = _slack(), MagicMock(spec=NotionClient)
    safe = ModerationResult(is_violation=False, severity="low", categories=[], rationale="挨拶", recommended_reply="")

    resp = handle_new_message(context=build_context({}, None, "app_inspect"), cfg=mock_config,
                              inspect_event=_event(), slack_client=slack, notion=notion,
                              moderate_text=lambda _t: safe)

    assert resp["body"] == "ok"
    slack.chat_postMessage.assert_not_called()


# --- 編集された投稿: 違反の記録を閉じない ---------------------------------------

def test_edited_message_judge_failed_does_not_close_violation(mock_config):
    slack, notion = _slack(), MagicMock(spec=NotionClient)
    notion.find_violation_by_message_ts.return_value = {
        "id": "page-1", "properties": {"対応ステータス": {"select": {"name": "警告済み"}}}}

    resp = handle_edited_message(context=build_context({}, None, "app_inspect"), cfg=mock_config,
                                 inspect_event=_event("edited_message"), slack_client=slack, notion=notion,
                                 moderate_text=lambda _t: _failed())

    assert resp["body"] == "judge_failed"
    notion.mark_closed_by_edit.assert_not_called()
    text = slack.chat_postMessage.call_args.kwargs["text"]
    assert "判定できなかった編集された投稿" in text


# --- app_batch: 失敗を「違反なし」と分けて数える ---------------------------------

def test_batch_counts_judge_failed(mocker):
    cfg = MagicMock(use_mock_openai=False, detection_mode="bedrock", bedrock_model_id="apac.amazon.nova-lite-v1:0",
                    max_messages_per_invoke=10, sleep_ms=0)
    mocker.patch("app_batch.handler.load_config", return_value=cfg)
    mocker.patch("app_batch.handler.WebClient")
    mocker.patch("app_batch.handler.iter_channel_messages", return_value=iter([
        {"ts": "1.0", "text": "a", "user": "U1"}, {"ts": "2.0", "text": "b", "user": "U2"}]))
    mocker.patch("app_batch.handler.run_moderation", return_value=_failed())

    from app_batch.handler import lambda_handler
    result = lambda_handler({"team_id": "T1", "channel_id": "C1", "dry_run": True},
                            MagicMock(aws_request_id="req", function_name="batch"))

    assert result["ok"] is True
    assert result["judge_failed"] == 2
    assert result["violations"] == 0
