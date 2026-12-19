from src.tests.plugin_modules import plugin_paths_for
import importlib.util
from pathlib import Path


BACKEND_PATH = plugin_paths_for(__file__).root / "backend" / "__init__.py"
SPEC = importlib.util.spec_from_file_location("message_feishu_backend_for_tests", BACKEND_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_invalid_action_is_rejected():
    plugin = MODULE.FeishuMessageChannelPlugin()

    assert plugin.plugin_message_channel({"action": "bogus"}) == {
        "ok": False,
        "error": "unsupported action: bogus",
    }


def test_render_text_uses_template_values():
    plugin = MODULE.FeishuMessageChannelPlugin()
    plugin.get_setting = lambda key, default="": (
        "{site_name}|{title}|{recipient_count}"
        if key == "message_template"
        else default
    )

    assert plugin._render_text({
        "message": {"title": "告警", "content": "内容"},
        "site": {"name": "Tenon", "url": "https://example.com"},
        "recipients": ["a", "b"],
    }) == "Tenon|告警|2"


def test_send_uses_named_network_egress():
    plugin = MODULE.FeishuMessageChannelPlugin()
    settings = {
        "enabled": True,
        "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/test",
        "secret": "",
        "message_template": "{title}:{content}",
        "timeout_seconds": 5,
    }
    plugin.get_setting = lambda key, default="": settings.get(key, default)
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {"code": 0}

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    plugin.http_post = fake_post

    result = plugin.plugin_message_channel({
        "action": "send",
        "message": {"title": "标题", "content": "正文"},
    })

    assert result == {"ok": True}
    assert calls[0][0] == "https://open.feishu.cn/open-apis/bot/v2/hook/test"
    assert calls[0][1]["egress"] == MODULE.FEISHU_EGRESS
    assert calls[0][1]["json"]["content"]["text"] == "标题:正文"
