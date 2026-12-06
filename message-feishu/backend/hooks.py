"""message-feishu Hook 声明 — 替代 YAML 中的业务定义。"""

from __future__ import annotations

from src.plugin_sdk.hooks import plugin_hook


@plugin_hook(name="message_channel")
def _hook_message_channel(*args, **kwargs):
    from . import _plugin_instance
    if _plugin_instance is not None:
        return _plugin_instance.plugin_message_channel(*args, **kwargs)
    return {"ok": False, "error": "plugin not loaded"}
