"""投稿の増加・Bedrock の上限への耐性のテスト (docs/pjt04/o8_review.md の R1・R2・R4)。AWS には接続しない。"""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import app_inspect.services.violation_detector as vd
from app_inspect.services.violation_detector import ViolationDetector

MODEL_ID = "apac.amazon.nova-lite-v1:0"


@pytest.fixture
def articles_file(tmp_path):
    data = {"articles": [
        {"id": "11-xiii", "article": "第11条(xiii)", "content": "外部コミュニティへの勧誘や宣伝広告", "category": "宣伝・勧誘"},
        {"id": "11-xvi", "article": "第11条(xvi)", "content": "その他不適切な行為", "category": "不適切行為"},
    ]}
    path = tmp_path / "articles.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _tool_response(name, answer):
    return {
        "output": {"message": {"role": "assistant", "content": [
            {"toolUse": {"toolUseId": "t1", "name": name, "input": answer}}]}},
        "stopReason": "tool_use",
        "usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120},
    }


def _detector(articles_file, bedrock):
    client = MagicMock()
    client.api_key = "sk-test"
    return ViolationDetector(openai_client=client, judge_model=MODEL_ID, articles_path=articles_file,
                             detection_mode="bedrock", bedrock_client=bedrock)


class _Clock:
    """time.monotonic の代わり。converse を呼ぶたびに進める"""
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# --- R2: 判定の時間の予算 ---

def test_budget_exceeded_before_stage2_keeps_warn(monkeypatch, articles_file):
    # 1 段目で違反と判定した後に予算が切れたら、2 段目 (条文の選択) を始めず、候補の 1 番目の条文で違反として扱う
    # (2 段目の失敗の既存の扱いと同じ。違反を見逃さない)
    clock = _Clock()
    monkeypatch.setattr(vd.time, "monotonic", clock)
    bedrock = MagicMock()

    def converse(**kwargs):
        clock.t += 30  # 1 段目に 30 秒かかった (予算 25 秒を超えた)
        return _tool_response("warn_decision_cands", {
            "act": "勧誘", "policy": "外部への勧誘", "candidates": ["11-xiii", "11-xvi"],
            "reason": "勧誘", "decision": "warn"})
    bedrock.converse.side_effect = converse

    result = _detector(articles_file, bedrock).detect("text")

    assert bedrock.converse.call_count == 1  # 2 段目は始めない
    assert result.is_violation is True
    assert result.article_id == "11-xiii"
    assert result.judge_failed is False


def test_budget_exceeded_before_stage1_is_judge_failure(monkeypatch, articles_file):
    clock = _Clock()
    monkeypatch.setattr(vd.time, "monotonic", clock)
    monkeypatch.setenv("BEDROCK_JUDGE_BUDGET_SEC", "1")
    bedrock = MagicMock()
    det = _detector(articles_file, bedrock)
    real_render = vd._render_template

    def slow_render(*args, **kwargs):
        clock.t += 5  # 呼び出しの前に予算を使い切った
        return real_render(*args, **kwargs)
    monkeypatch.setattr(vd, "_render_template", slow_render)

    result = det.detect("text")

    bedrock.converse.assert_not_called()
    assert result.is_violation is False
    assert result.judge_failed is True
    assert result.reason.startswith(vd.JUDGE_ERROR_PREFIX)
    assert "予算" in result.reason


def test_model_error_retry_skipped_when_budget_exceeded(monkeypatch, articles_file):
    from botocore.exceptions import ClientError
    clock = _Clock()
    monkeypatch.setattr(vd.time, "monotonic", clock)
    bedrock = MagicMock()

    def converse(**kwargs):
        clock.t += 26
        raise ClientError({"Error": {"Code": "ModelErrorException", "Message": "x"}}, "Converse")
    bedrock.converse.side_effect = converse

    result = _detector(articles_file, bedrock).detect("text")

    assert bedrock.converse.call_count == 1
    assert result.judge_failed is True


def test_budget_resets_per_post(monkeypatch, articles_file):
    clock = _Clock()
    monkeypatch.setattr(vd.time, "monotonic", clock)
    bedrock = MagicMock()
    bedrock.converse.return_value = _tool_response("warn_decision_cands", {
        "act": "雑談", "policy": "なし", "candidates": [], "reason": "雑談", "decision": "safe"})
    det = _detector(articles_file, bedrock)

    det.detect("one")
    clock.t += 100  # 前の投稿から時間がたっても、次の投稿は新しい予算で判定する
    result = det.detect("two")

    assert result.judge_failed is False
    assert bedrock.converse.call_count == 2


@pytest.mark.parametrize("value,expected", [
    (None, vd.BEDROCK_JUDGE_BUDGET_SECONDS), ("12", 12.0), ("abc", vd.BEDROCK_JUDGE_BUDGET_SECONDS),
    ("0", vd.BEDROCK_JUDGE_BUDGET_SECONDS), ("-5", vd.BEDROCK_JUDGE_BUDGET_SECONDS)])
def test_budget_env(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("BEDROCK_JUDGE_BUDGET_SEC", raising=False)
    else:
        monkeypatch.setenv("BEDROCK_JUDGE_BUDGET_SEC", value)
    assert vd._bedrock_judge_budget_seconds() == expected


def test_worst_case_fits_lambda_timeout():
    # 予算の終わりに始めた呼び出し (再試行を含む) が終わっても、app_inspect の Lambda の上限 (60 秒) に収まる
    one_call = vd.BEDROCK_MAX_ATTEMPTS * (vd.BEDROCK_CONNECT_TIMEOUT_SECONDS + vd.BEDROCK_READ_TIMEOUT_SECONDS)
    assert vd.BEDROCK_JUDGE_BUDGET_SECONDS + one_call + 5 <= 60


def test_bedrock_client_retry_config(mocker, monkeypatch, articles_file):
    monkeypatch.setenv("BEDROCK_REGION", "ap-northeast-1")
    fake = MagicMock()
    fake.converse.return_value = _tool_response("warn_decision_cands", {
        "act": "雑談", "policy": "なし", "candidates": [], "reason": "雑談", "decision": "safe"})
    make = mocker.patch("boto3.client", return_value=fake)

    _detector(articles_file, None).detect("text")

    cfg = make.call_args.kwargs["config"]
    assert cfg.retries == {"mode": "standard", "total_max_attempts": vd.BEDROCK_MAX_ATTEMPTS}
    assert cfg.read_timeout == vd.BEDROCK_READ_TIMEOUT_SECONDS


# --- R1: 既定のモデル ID は推論プロファイル ---

def test_default_model_is_inference_profile():
    from app_inspect.services.config import DEFAULT_BEDROCK_MODEL_ID
    assert DEFAULT_BEDROCK_MODEL_ID == "apac.amazon.nova-lite-v1:0"


# --- R4: app_batch は Lambda の残り時間を見て止まる ---

def _cfg():
    cfg = MagicMock()
    cfg.use_mock_openai = True
    cfg.max_messages_per_invoke = 100
    cfg.sleep_ms = 0
    return cfg


def _run_batch(remaining_values):
    remaining = iter(remaining_values)
    ctx = SimpleNamespace(aws_request_id="req-test", function_name="aie09bot-batch-scan",
                          get_remaining_time_in_millis=lambda: next(remaining))
    with patch("app_batch.handler.load_config", return_value=_cfg()), \
         patch("app_batch.handler.WebClient"), \
         patch("app_batch.handler.NotionClient"), \
         patch("app_batch.handler.iter_channel_messages") as mock_iter:
        mock_iter.return_value = iter([
            {"ts": "1.0", "text": "a", "user": "U1"},
            {"ts": "2.0", "text": "b", "user": "U1"},
            {"ts": "3.0", "text": "c", "user": "U1"},
        ])
        from app_batch.handler import lambda_handler
        return lambda_handler({"team_id": "T1", "channel_id": "C1", "dry_run": True}, ctx)


def test_batch_stops_before_lambda_timeout():
    from app_batch.handler import BATCH_TIME_RESERVE_MS
    result = _run_batch([800_000, 500_000, BATCH_TIME_RESERVE_MS - 1, 0])

    assert result["ok"] is True
    assert result["scanned"] == 2
    assert result["stopped_by_time"] is True
    assert result["next_oldest"] == "3.0"
    # 投稿は新しい順に来る (3 件目がいちばん古い)。続きは latest=2.0 (最後に判定した投稿。latest はその投稿を含まない)
    assert result["next_latest"] == "2.0"


def test_batch_runs_to_end_with_enough_time():
    result = _run_batch([800_000] * 10)

    assert result["scanned"] == 3
    assert result["stopped_by_time"] is False
    assert result["next_oldest"] is None
    assert result["next_latest"] is None


def test_batch_max_reached_returns_next_latest():
    cfg = _cfg()
    cfg.max_messages_per_invoke = 1
    with patch("app_batch.handler.load_config", return_value=cfg), \
         patch("app_batch.handler.WebClient"), \
         patch("app_batch.handler.NotionClient"), \
         patch("app_batch.handler.iter_channel_messages", return_value=iter([
             {"ts": "9.0", "text": "a", "user": "U1"}, {"ts": "8.0", "text": "b", "user": "U1"}])):
        from app_batch.handler import lambda_handler
        result = lambda_handler({"team_id": "T1", "channel_id": "C1", "dry_run": True},
                                SimpleNamespace(aws_request_id="r", function_name="f"))
    assert result["scanned"] == 1
    assert result["next_latest"] == "9.0"


def test_batch_without_remaining_time_api():
    # context に get_remaining_time_in_millis が無くても (ローカルの実行など) 最後まで動く
    with patch("app_batch.handler.load_config", return_value=_cfg()), \
         patch("app_batch.handler.WebClient"), \
         patch("app_batch.handler.NotionClient"), \
         patch("app_batch.handler.iter_channel_messages",
               return_value=iter([{"ts": "1.0", "text": "a", "user": "U1"}])):
        from app_batch.handler import lambda_handler
        result = lambda_handler({"team_id": "T1", "channel_id": "C1", "dry_run": True},
                                SimpleNamespace(aws_request_id="r", function_name="f"))
    assert result["scanned"] == 1
    assert result["stopped_by_time"] is False
