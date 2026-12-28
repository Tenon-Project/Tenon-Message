"""企业微信消息渠道后端单元测试。

验证 action 分发、CSV 配置解析、声明式网络出口使用，以及 v3 插件声明。
"""

from src.tests.plugin_modules import plugin_paths_for
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import yaml


BACKEND_PATH = plugin_paths_for(__file__).root / "backend" / "__init__.py"
ROOT = plugin_paths_for(__file__).root


def _backend():
    """按文件路径加载 backend 模块，返回已执行的模块对象。"""
    spec = importlib.util.spec_from_file_location("message_wecom_backend_for_tests", BACKEND_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _context(settings, network=None):
    """以给定配置与网络替身构造最小插件上下文。"""
    return SimpleNamespace(
        settings=SimpleNamespace(get=lambda key, default=None: settings.get(key, default)),
        network=network,
    )


def test_invalid_action_is_rejected():
    """验证未知 action 被拒绝并返回错误信息。"""
    assert _backend().message_channel(_context({}), {"action": "bogus"}) == {
        "ok": False, "error": "unsupported action: bogus",
    }


def test_csv_settings_are_parsed_from_declared_settings():
    """验证逗号分隔配置解析为去空白列表。"""
    assert _backend()._csv_setting(_context({"mentioned_list": "a, b, c"}), "mentioned_list") == ["a", "b", "c"]


def test_send_uses_declared_network_egress():
    """验证发送经声明出口投递且 @ 列表正确。"""
    backend = _backend()
    calls = []

    class Response:
        """测试用 HTTP 响应替身。"""

        status_code = 200

        @staticmethod
        def json():
            """返回固定的成功响应体。"""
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
    """验证清单声明 v3 且仅注册 message_channel 一个 Hook。"""
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    source = BACKEND_PATH.read_text(encoding="utf-8")
    assert manifest["api_version"] == 2
    assert manifest["sdk_version"] == "^3.0"
    assert "src.apps.plugin.base" not in source
    hooks = _backend().plugin.get_hook_definitions()["plugin_hooks"]
    assert [(item["name"], item["handler"].__name__) for item in hooks] == [("message_channel", "message_channel")]
