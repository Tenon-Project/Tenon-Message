"""飞书消息渠道后端单元测试。

验证 action 分发、文本模板渲染，以及发送走命名网络出口与消息体内容。
"""

from src.tests.plugin_modules import plugin_paths_for
import importlib.util
from pathlib import Path


BACKEND_PATH = plugin_paths_for(__file__).root / "backend" / "__init__.py"
SPEC = importlib.util.spec_from_file_location("message_feishu_backend_for_tests", BACKEND_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_invalid_action_is_rejected():
    """验证未知 action 被拒绝并返回错误信息。"""
    plugin = MODULE.FeishuMessageChannelPlugin()

    assert plugin.plugin_message_channel({"action": "bogus"}) == {
        "ok": False,
        "error": "unsupported action: bogus",
    }


def test_render_text_uses_template_values():
    """验证文本消息按模板占位符渲染出正确内容。"""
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
    """验证发送经命名出口投递且文本消息体正确。"""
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
        """测试用 HTTP 响应替身。"""

        status_code = 200

        def json(self):
            """返回固定的成功响应体。"""
            return {"code": 0}

    def fake_post(url, **kwargs):
        """记录调用参数并返回成功响应。"""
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
