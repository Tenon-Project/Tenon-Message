"""飞书消息渠道插件后端。

通过 message_channel Hook 提供渠道描述与发送能力：向飞书自定义机器人
Webhook 投递文本或级别交互卡片消息，配置签名密钥时附带 HMAC-SHA256
签名。
"""

import base64
import hashlib
import hmac
import re
import time
from collections.abc import Mapping

from src.plugin_sdk import Log, PluginService

try:
    from . import hooks  # noqa: F401
except ImportError:
    if str(__package__ or "").startswith("plugins."):
        raise
    hooks = None

# 全局插件实例引用 — hooks.py 通过此引用调用插件方法
_plugin_instance: 'FeishuMessageChannelPlugin | None' = None


FEISHU_EGRESS = "feishu_webhook"
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}|\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_LEVEL_CARD_COLOR = {
    "info": "blue",
    "success": "green",
    "warning": "orange",
    "error": "red",
}


def _safe_render(template: str, values: Mapping[str, object]) -> str:
    """渲染模板占位符，缺失或为 None 的键替换为空串。"""

    def _replace(match: re.Match[str]) -> str:
        """提取占位符键名，缺失或为 None 时返回空串，否则返回字符串化取值。"""
        key = match.group(1) or match.group(2) or ""
        if key not in values or values[key] is None:
            return ""
        return str(values[key])

    return _PLACEHOLDER_RE.sub(_replace, str(template or ""))


class FeishuMessageChannelPlugin(PluginService):
    """飞书消息渠道插件服务：文本/卡片消息构造、签名与 Webhook 投递。"""

    plugin_id = "message-feishu"
    plugin_name = "飞书消息渠道"
    version = "1.0.0"
    author = "Tenon"
    description = "通过飞书自定义机器人发送系统消息通知（支持文本与级别卡片）。"

    def on_load(self):
        """插件加载时记录全局实例引用供 Hook 转发调用。"""
        global _plugin_instance
        _plugin_instance = self
        Log.info("飞书消息渠道插件已加载")

    def on_unload(self):
        """插件卸载时清空全局实例引用。"""
        global _plugin_instance
        _plugin_instance = None
        Log.info("飞书消息渠道插件已卸载")

    def plugin_message_channel(self, payload=None):
        """按 action 分发渠道描述或消息发送请求。

        Args:
            payload: 请求载荷，action 取 describe 或 send。

        Returns:
            describe 返回渠道描述字典；send 返回发送结果；未知 action
            返回带 error 的失败字典。
        """
        payload = payload or {}
        action = str(payload.get("action") or "describe")
        if action == "describe":
            return self._describe()
        if action == "send":
            return self._send(payload)
        return {"ok": False, "error": f"unsupported action: {action}"}

    def _describe(self):
        """返回飞书渠道的描述与配置状态。"""
        webhook = str(self.get_setting("webhook_url", "") or "").strip()
        enabled = bool(self.get_setting("enabled", True))
        return {
            "id": "feishu",
            "name": "飞书",
            "plugin_id": self.plugin_id,
            "description": "通过飞书自定义机器人发送文本或交互卡片消息。",
            "enabled": enabled,
            "configured": bool(webhook),
            "order": 110,
            "icon": "mdi-message-processing-outline",
        }

    def _send(self, payload):
        """构造文本或卡片消息体并按需签名后投递到飞书 Webhook。"""
        webhook = str(self.get_setting("webhook_url", "") or "").strip()
        if not bool(self.get_setting("enabled", True)):
            return {"ok": True, "skipped": True}
        if not webhook:
            return {"ok": False, "error": "missing feishu webhook_url"}

        template_ctx = payload.get("template") if isinstance(payload.get("template"), Mapping) else {}
        fmt = str(template_ctx.get("format") or "text").lower()
        if fmt == "card":
            body = self._build_card_body(payload, template_ctx)
        else:
            body = {
                "msg_type": "text",
                "content": {"text": self._render_text(payload, template_ctx)},
            }
        secret = str(self.get_setting("secret", "") or "").strip()
        if secret:
            timestamp = str(int(time.time()))
            body["timestamp"] = timestamp
            body["sign"] = self._sign(timestamp, secret)

        timeout = self._timeout()
        response = self.http_post(webhook, json=body, timeout=timeout, egress=FEISHU_EGRESS)
        if response.status_code >= 400:
            return {"ok": False, "error": f"feishu http {response.status_code}"}
        try:
            data = response.json()
        except Exception:
            data = {}
        code = data.get("code", data.get("StatusCode", 0))
        if code not in (0, "0", None):
            return {"ok": False, "error": str(data.get("msg") or data.get("StatusMessage") or data)}
        return {"ok": True}

    def _build_card_body(self, payload, template_ctx):
        """按消息级别构造带颜色头部与可选跳转按钮的交互卡片消息体。"""
        message = payload.get("message") if isinstance(payload.get("message"), Mapping) else {}
        site = payload.get("site") if isinstance(payload.get("site"), Mapping) else {}
        level = str(message.get("level") or "info").lower()
        header_color = _LEVEL_CARD_COLOR.get(level, "blue")
        site_name = str(site.get("name") or "").strip()
        title = str(template_ctx.get("rendered_title") or message.get("title") or "系统通知")
        content = str(template_ctx.get("rendered_content") or message.get("content") or "")
        header_title = f"【{site_name}】{title}" if site_name else title

        elements = [
            {
                "tag": "markdown",
                "content": content,
            }
        ]
        site_url = str(site.get("url") or "").strip().rstrip("/")
        link_url = str(message.get("link_url") or "").strip()
        action_url = f"{site_url}{link_url}" if (site_url and link_url.startswith("/")) else ""
        if action_url:
            link_label = str(message.get("link_label") or "查看详情")
            elements.append({
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": link_label},
                        "type": "primary",
                        "url": action_url,
                    }
                ],
            })
        return {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "template": header_color,
                    "title": {"tag": "plain_text", "content": header_title},
                },
                "elements": elements,
            },
        }

    def _render_text(self, payload, template_ctx=None):
        """按消息模板配置渲染文本消息内容。"""
        template_ctx = template_ctx if isinstance(template_ctx, Mapping) else {}
        message = payload.get("message") or {}
        site = payload.get("site") or {}
        values = {
            "site_name": site.get("name") or "",
            "site_url": site.get("url") or "",
            "title": template_ctx.get("rendered_title") or message.get("title") or "",
            "content": template_ctx.get("rendered_content") or message.get("content") or "",
            "category": message.get("category") or "",
            "level": message.get("level") or "info",
            "recipient_count": len(payload.get("recipients") or []),
        }
        template = str(self.get_setting("message_template", "") or "【{site_name}】{title}\n{content}")
        return _safe_render(template, values)

    @staticmethod
    def _sign(timestamp, secret):
        """按飞书签名规范计算 timestamp+secret 的 HMAC-SHA256 Base64 签名。"""
        string_to_sign = f"{timestamp}\n{secret}"
        digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        return base64.b64encode(digest).decode("utf-8")

    def _timeout(self):
        """读取请求超时秒数，限制在 1-30 秒，异常时回退 5 秒。"""
        try:
            return max(1, min(30, int(self.get_setting("timeout_seconds", 5))))
        except Exception:
            return 5


plugin = FeishuMessageChannelPlugin()
