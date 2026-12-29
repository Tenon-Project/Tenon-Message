"""企业微信消息渠道插件后端。

通过 message_channel Hook 提供渠道描述与发送能力：向企业微信群机器人
Webhook 投递文本或 Markdown 消息，支持按配置与收件人手机号自动 @ 成员。
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from src.plugin_sdk import Plugin


plugin = Plugin("message-wecom")
WECOM_EGRESS = "wecom_webhook"
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}|\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _safe_render(template: str, values: Mapping[str, object]) -> str:
    """渲染模板占位符，缺失或为 None 的键替换为空串。"""

    def _replace(match: re.Match[str]) -> str:
        """提取占位符键名，缺失或为 None 时返回空串，否则返回字符串化取值。"""
        key = match.group(1) or match.group(2) or ""
        if key not in values or values[key] is None:
            return ""
        return str(values[key])

    return _PLACEHOLDER_RE.sub(_replace, str(template or ""))


@plugin.lifecycle("load")
def on_load(ctx):
    """插件加载时记录日志。"""
    ctx.log.info("企业微信消息渠道插件已加载")


@plugin.lifecycle("unload")
def on_unload(ctx):
    """插件卸载时记录日志。"""
    ctx.log.info("企业微信消息渠道插件已卸载")


@plugin.plugin_hook("message_channel", description="提供企业微信消息渠道描述和发送能力。")
def message_channel(ctx, payload=None, **_kwargs):
    """按 action 分发渠道描述或消息发送请求。

    Args:
        ctx: 插件上下文，提供 settings 配置与受控网络出口。
        payload: 请求载荷，action 取 describe 或 send。

    Returns:
        describe 返回渠道描述字典；send 返回发送结果；未知 action
        返回带 error 的失败字典。
    """
    normalized = payload if isinstance(payload, Mapping) else {}
    action = str(normalized.get("action") or "describe")
    if action == "describe":
        return _describe(ctx)
    if action == "send":
        return _send(ctx, normalized)
    return {"ok": False, "error": f"unsupported action: {action}"}


def _describe(ctx):
    """返回企业微信渠道的描述与配置状态。"""
    webhook = str(ctx.settings.get("webhook_url", "") or "").strip()
    return {
        "id": "wecom",
        "name": "企业微信",
        "plugin_id": "message-wecom",
        "description": "通过企业微信群机器人发送文本或 Markdown 消息（支持自动 @ 收件人手机号）。",
        "enabled": bool(ctx.settings.get("enabled", True)),
        "configured": bool(webhook),
        "order": 120,
        "icon": "mdi-wechat",
    }


def _send(ctx, payload):
    """构造文本或 Markdown 消息体并投递到企业微信 Webhook。"""
    webhook = str(ctx.settings.get("webhook_url", "") or "").strip()
    if not bool(ctx.settings.get("enabled", True)):
        return {"ok": True, "skipped": True}
    if not webhook:
        return {"ok": False, "error": "missing wecom webhook_url"}

    template_ctx = payload.get("template") if isinstance(payload.get("template"), Mapping) else {}
    fmt = str(template_ctx.get("format") or "text").lower()

    if fmt == "markdown":
        body = {
            "msgtype": "markdown",
            "markdown": {"content": _render_markdown(ctx, payload, template_ctx)},
        }
    else:
        text = {"content": _render_text(ctx, payload, template_ctx)}
        mentioned_list = _csv_setting(ctx, "mentioned_list")
        mentioned_mobile_list = _resolve_mentioned_mobiles(ctx, payload)
        if mentioned_list:
            text["mentioned_list"] = mentioned_list
        if mentioned_mobile_list:
            text["mentioned_mobile_list"] = mentioned_mobile_list
        body = {"msgtype": "text", "text": text}

    response = ctx.network.post(
        WECOM_EGRESS,
        url=webhook,
        json=body,
        timeout=_timeout(ctx),
    )
    if response.status_code >= 400:
        return {"ok": False, "error": f"wecom http {response.status_code}"}
    try:
        data = response.json()
    except Exception:
        data = {}
    if data.get("errcode", 0) not in (0, "0"):
        return {"ok": False, "error": str(data.get("errmsg") or data)}
    return {"ok": True}


def _resolve_mentioned_mobiles(ctx, payload):
    """合并配置中的 @ 手机号与收件人手机号并去重。"""
    mobiles = _csv_setting(ctx, "mentioned_mobile_list")
    seen = set(mobiles)
    for item in payload.get("recipients") or ():
        if not isinstance(item, Mapping):
            continue
        phone = str(item.get("phone") or "").strip()
        if phone and phone not in seen:
            seen.add(phone)
            mobiles.append(phone)
    return mobiles


def _render_markdown(ctx, payload, template_ctx):
    """渲染 Markdown 消息：带级别的彩色标题、站点前缀与可选跳转链接。"""
    message = payload.get("message") if isinstance(payload.get("message"), Mapping) else {}
    site = payload.get("site") if isinstance(payload.get("site"), Mapping) else {}
    site_name = str(site.get("name") or "").strip()
    title = str(template_ctx.get("rendered_title") or message.get("title") or "")
    content = str(template_ctx.get("rendered_content") or message.get("content") or "")
    level = str(message.get("level") or "info").lower()
    color = {"error": "warning", "warning": "warning", "success": "info"}.get(level, "comment")
    header = f"### <font color=\"{color}\">{title}</font>"
    prefix = f"> **{site_name}**\n" if site_name else ""
    site_url = str(site.get("url") or "").strip().rstrip("/")
    link_url = str(message.get("link_url") or "").strip()
    link_line = ""
    if site_url and link_url.startswith("/"):
        link_label = str(message.get("link_label") or "查看详情")
        link_line = f"\n\n[{link_label}]({site_url}{link_url})"
    return f"{prefix}{header}\n{content}{link_line}"


def _render_text(ctx, payload, template_ctx=None):
    """按消息模板配置渲染文本消息内容。"""
    template_ctx = template_ctx if isinstance(template_ctx, Mapping) else {}
    message = payload.get("message") if isinstance(payload.get("message"), Mapping) else {}
    site = payload.get("site") if isinstance(payload.get("site"), Mapping) else {}
    values = {
        "site_name": site.get("name") or "",
        "site_url": site.get("url") or "",
        "title": template_ctx.get("rendered_title") or message.get("title") or "",
        "content": template_ctx.get("rendered_content") or message.get("content") or "",
        "category": message.get("category") or "",
        "level": message.get("level") or "info",
        "recipient_count": len(payload.get("recipients") or []),
    }
    template = str(ctx.settings.get("message_template", "") or "【{site_name}】{title}\n{content}")
    return _safe_render(template, values)


def _csv_setting(ctx, key):
    """解析逗号分隔的配置项为去空白的列表。"""
    raw = str(ctx.settings.get(key, "") or "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def _timeout(ctx):
    """读取请求超时秒数，限制在 1-30 秒，异常时回退 5 秒。"""
    try:
        return max(1, min(30, int(ctx.settings.get("timeout_seconds", 5))))
    except Exception:
        return 5
