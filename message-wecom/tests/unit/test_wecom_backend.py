from src.tests.plugin_modules import plugin_paths_for
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import yaml


BACKEND_PATH = plugin_paths_for(__file__).root / "backend" / "__init__.py"
ROOT = plugin_paths_for(__file__).root


def _backend():
    spec = importlib.util.spec_from_file_location("message_wecom_backend_for_tests", BACKEND_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _context(settings, network=None):
    return SimpleNamespace(
        settings=SimpleNamespace(get=lambda key, default=None: settings.get(key, default)),
        network=network,
    )


def test_invalid_action_is_rejected():
    assert _backend().message_channel(_context({}), {"action": "bogus"}) == {
        "ok": False, "error": "unsupported action: bogus",
    }


def test_csv_settings_are_parsed_from_declared_settings():
    assert _backend()._csv_setting(_context({"mentioned_list": "a, b, c"}), "mentioned_list") == ["a", "b", "c"]


def test_send_uses_declared_network_egress():
    backend = _backend()
    calls = []

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"errcode": 0}

    network = SimpleNamespace(post=lambda egress, **kwargs: calls.append((egress, kwargs)) or Response())
    ctx = _context({
        "enabled": True,
        "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
        "mentioned_list": "a,b",
        "mentioned_mobile_list": "",
        "message_template": "{title}:{content}",
        "timeout_seconds": 5,
    }, network)
    result = backend.message_channel(ctx, {"action": "send", "message": {"title": "标题", "content": "正文"}})
    assert result == {"ok": True}
    assert calls[0][0] == backend.WECOM_EGRESS
    assert calls[0][1]["url"] == "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test"
    assert calls[0][1]["json"]["text"]["mentioned_list"] == ["a", "b"]


def test_wecom_uses_v3_plugin_declarations():
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    source = BACKEND_PATH.read_text(encoding="utf-8")
    assert manifest["api_version"] == 2
    assert manifest["sdk_version"] == "^3.0"
    assert "src.apps.plugin.base" not in source
    hooks = _backend().plugin.get_hook_definitions()["plugin_hooks"]
    assert [(item["name"], item["handler"].__name__) for item in hooks] == [("message_channel", "message_channel")]
