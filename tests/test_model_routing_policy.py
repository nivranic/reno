"""Local development runs on the coding-plan channel (GLM-5.3* via /api/anthropic).

These tests pin the policy decided on 2026-12-01: every default model must be a
GLM-5.3* model, because the pay-as-you-go (paas) quota is empty and any paas
model fails immediately with 429/1113. They are policy guards, not behaviour
tests - the per-path routing behaviour lives in tests/test_model_budget.py.
"""
import pytest

from reno import config, llm


def test_every_default_model_stays_on_the_coding_plan_channel():
    defaults = config.DEFAULTS
    models = [defaults["atomize_model"], defaults["vlm_model"], *defaults["judge_models"]]
    assert models, "a default model list is required"
    for model in models:
        assert llm._is_anthropic(model), f"{model} would be billed to the empty paas quota"


def test_ask_and_summary_default_to_the_plan_model():
    defaults = config.DEFAULTS
    # Empty values mean "use atomize_model" - the coding-plan model.
    assert defaults["ask_model"] == ""
    assert defaults["summary_model"] == ""
    assert llm._is_anthropic(defaults["atomize_model"])


def test_vision_routes_the_default_vlm_model_through_the_anthropic_body(monkeypatch, tmp_path):
    image = tmp_path / "frame.jpg"
    image.write_bytes(b"synthetic frame")
    captured = {}

    monkeypatch.setattr(config, "get", lambda key="", default=None: {
        "vlm_model": config.DEFAULTS["vlm_model"],
        "llm_thinking_enabled": False,
    }.get(key, default))

    def spy(body, timeout=120):
        captured.update(body)
        return "{}"

    monkeypatch.setattr(llm, "_post_anthropic_body", spy)
    assert llm.vision(str(image), "observe") == "{}"
    assert captured["model"] == config.DEFAULTS["vlm_model"]


@pytest.mark.parametrize("code,message,terminal", [
    ("1113", "余额不足或无可用资源包,请充值。", True),
    ("1305", "overloaded", False),
    (None, "余额不足或无可用资源包", True),
])
def test_terminal_provider_error_detection(code, message, terminal):
    body = ('{"error": {"code": %s, "message": "%s"}}'
            % ("null" if code is None else f'"{code}"', message)).encode("utf-8")
    response = type("R", (), {"body": body})()
    assert llm._terminal_provider_error(response) is terminal


def test_terminal_provider_error_ignores_non_json_bodies():
    response = type("R", (), {"body": b"<html>gateway</html>"})()
    assert llm._terminal_provider_error(response) is False

