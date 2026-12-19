from src.tests.plugin_modules import plugin_paths_for
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import yaml


BACKEND_PATH = plugin_paths_for(__file__).root / "backend" / "__init__.py"
ROOT = plugin_paths_for(__file__).root


def _backend():
    spec = importlib.util.spec_from_file_location("message_aliyun_sms_backend_for_tests", BACKEND_PATH)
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


def test_phone_numbers_are_parsed_from_declared_setting():
    assert _backend()._phone_numbers(_context({"phone_numbers": "+86123, 456 ,789"})) == ["+86123", "456", "789"]


def test_template_params_parse_json_setting_and_render_values():
    backend = _backend()
    rendered = backend._template_params(_context({
        "template_param_json": '{"summary": "{site_name} | {title} | {recipient_count}", "raw": 3}',
    }), {
        "message": {"title": "告警", "content": "内容"},
        "site": {"name": "Tenon", "url": "https://example.com"},
        "recipients": ["a", "b"],
    })
    assert rendered == {"summary": "Tenon | 告警 | 2", "raw": 3}


def test_send_uses_declared_network_egress():
    backend = _backend()
    calls = []

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"Code": "OK", "RequestId": "req-1"}

    network = SimpleNamespace(get=lambda egress, **kwargs: calls.append((egress, kwargs)) or Response())
    ctx = _context({
        "enabled": True, "access_key_id": "ak", "access_key_secret": "secret", "sign_name": "Tenon",
        "template_code": "SMS_1", "phone_numbers": "13800000000", "template_param_json": '{"title":"{title}"}',
        "endpoint": "https://dysmsapi.aliyuncs.com", "timeout_seconds": 5,
    }, network)
    result = backend.message_channel(ctx, {"action": "send", "message": {"title": "告警", "content": "内容"}})
    assert result == {"ok": True, "request_id": "req-1"}
    assert calls[0][0] == backend.ALIYUN_SMS_EGRESS
    assert calls[0][1]["url"] == "https://dysmsapi.aliyuncs.com"


def test_aliyun_sms_uses_v3_plugin_declarations():
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    source = BACKEND_PATH.read_text(encoding="utf-8")
    assert manifest["api_version"] == 2
    assert manifest["sdk_version"] == "^3.0"
    assert "src.apps.plugin.base" not in source
    hooks = _backend().plugin.get_hook_definitions()["plugin_hooks"]
    assert [(item["name"], item["handler"].__name__) for item in hooks] == [("message_channel", "message_channel")]
