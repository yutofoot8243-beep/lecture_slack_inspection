"""app_inspect を DETECTION_MODE=bedrock で動かすときの設定とハンドラーのテスト。

- bedrock のときは OpenAI のキーを SSM から読まない・OpenAI のクライアントを作らない
- それ以外の方式では、今までどおり OpenAI のキーとモデルを使う
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app_inspect import handler
from app_inspect.services.config import DEFAULT_BEDROCK_MODEL_ID, load_config


@pytest.fixture
def ssm(mocker):
    mocker.patch(
        "app_inspect.services.config.get_parameter_by_name",
        side_effect=lambda name: {"bot_token": "xoxb-dummy", "alert_channel_id": "C_ALERT"}.get(name.rsplit("/", 1)[-1], ""),
    )
    return mocker.patch("app_inspect.services.config.get_secret", return_value="dummy-secret")


def test_load_config_bedrock_skips_openai_key(monkeypatch, ssm):
    monkeypatch.setenv("DETECTION_MODE", " Bedrock ")
    monkeypatch.delenv("BEDROCK_MODEL_ID", raising=False)

    cfg = load_config("T_TEST")

    assert cfg.detection_mode == "bedrock"
    assert cfg.openai_api_key == ""
    assert cfg.bedrock_model_id == DEFAULT_BEDROCK_MODEL_ID
    assert "OPENAI_API_KEY_PARAM_NAME" not in [c.args[0] for c in ssm.call_args_list]


def test_load_config_bedrock_model_from_env(monkeypatch, ssm):
    monkeypatch.setenv("DETECTION_MODE", "bedrock")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "apac.amazon.nova-lite-v1:0")

    assert load_config("T_TEST").bedrock_model_id == "apac.amazon.nova-lite-v1:0"


@pytest.mark.parametrize("mode", [None, "auto", "decisions", "luna", "llm_score"])
def test_load_config_other_modes_read_openai_key(monkeypatch, ssm, mode):
    if mode is None:
        monkeypatch.delenv("DETECTION_MODE", raising=False)
    else:
        monkeypatch.setenv("DETECTION_MODE", mode)

    cfg = load_config("T_TEST")

    assert cfg.openai_api_key == "dummy-secret"
    assert "OPENAI_API_KEY_PARAM_NAME" in [c.args[0] for c in ssm.call_args_list]


def _cfg(**kw):
    base = dict(use_mock_openai=False, detection_mode="", bedrock_model_id=DEFAULT_BEDROCK_MODEL_ID,
                openai_api_key="sk-test", openai_model="gpt-6-luna")
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def quiet_handler(mocker):
    mocker.patch.object(handler, "log_info")
    mocker.patch.object(handler, "log_error")
    mocker.patch.object(handler, "emit_metric")
    notion = MagicMock()
    notion.query_workspace_page_id.return_value = None
    return notion


def test_moderation_executor_bedrock_uses_no_openai_client(mocker, quiet_handler):
    openai_cls = mocker.patch.object(handler, "OpenAI")
    run = mocker.patch.object(handler, "run_moderation", return_value="RESULT")

    moderate = handler._build_moderation_executor({}, _cfg(detection_mode="bedrock"), quiet_handler, "T_TEST")

    assert moderate("Join my WhatsApp group") == "RESULT"
    openai_cls.assert_not_called()
    run.assert_called_once_with(None, DEFAULT_BEDROCK_MODEL_ID, "Join my WhatsApp group", extra_articles=[])


def test_moderation_executor_openai_unchanged(mocker, quiet_handler):
    openai_cls = mocker.patch.object(handler, "OpenAI")
    run = mocker.patch.object(handler, "run_moderation", return_value="RESULT")

    moderate = handler._build_moderation_executor({}, _cfg(detection_mode="decisions"), quiet_handler, "T_TEST")
    moderate("hello")

    openai_cls.assert_called_once_with(api_key="sk-test")
    run.assert_called_once_with(openai_cls.return_value, "gpt-6-luna", "hello", extra_articles=[])
