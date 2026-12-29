"""SMTP 邮件消息渠道插件后端。

通过 message_channel Hook 提供渠道描述、邮件投递与连接测试能力：
密码以 Secret 引用注入，经宿主系统 SMTP 服务逐收件人发送邮件，正文
支持预编译模板或默认 HTML 模板渲染。
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from datetime import datetime, timezone

from src.plugin_sdk import Plugin
from src.plugin_sdk.system.smtp import SmtpConfiguration, SmtpMessage


plugin = Plugin("message-smtp")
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


# 默认 HTML 邮件模板：站点头部、称呼、正文、可选操作按钮与页脚
DEFAULT_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="UTF-8"><title>{title}</title></head>
<body style="margin:0;padding:24px 16px;background:#F3F6FA;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;margin:0 auto;">
<tr><td style="background:#1867C0;padding:20px 28px;border-radius:12px 12px 0 0;color:#FFFFFF;font-size:18px;font-weight:700;">{site_name}</td></tr>
<tr><td style="background:#FFFFFF;padding:26px 28px;border-radius:0 0 12px 12px;">
<div style="font-size:16px;font-weight:700;color:#0F172A;margin-bottom:12px;">你好：{name}</div>
<div style="font-size:14px;line-height:1.75;color:#334155;">{content}</div>
{action_button}
<div style="margin-top:32px;padding-top:14px;border-top:1px solid #E2E8F0;font-size:12px;color:#64748B;">温馨提醒：使用过程中如有任何问题，请联系系统管理员。</div>
</td></tr>
<tr><td style="padding:18px 24px 0;text-align:center;font-size:12px;color:#94A3B8;">Copyright © {year} {site_name} · 邮件由系统自动发送，请勿直接回复。</td></tr>
</table></body></html>"""


@plugin.lifecycle("load")
def on_load(ctx):
    """插件加载时记录日志。"""
    ctx.log.info("SMTP 邮件消息渠道插件已加载")


@plugin.lifecycle("unload")
def on_unload(ctx):
    """插件卸载时记录日志。"""
    ctx.log.info("SMTP 邮件消息渠道插件已卸载")


@plugin.plugin_hook("message_channel", description="提供 SMTP 邮件消息渠道描述、投递和连接测试能力。")
def message_channel(ctx, payload=None, **_kwargs):
    """按 action 分发渠道描述、邮件发送或连接测试请求。

    Args:
        ctx: 插件上下文，提供 settings 配置与系统 SMTP 服务。
        payload: 请求载荷，action 取 describe、send 或 test_connection。

    Returns:
        各 action 对应的结果字典；未知 action 返回带 error 的失败字典。
    """
    normalized = payload if isinstance(payload, Mapping) else {}
    action = str(normalized.get("action") or "describe")
    if action == "describe":
        return _describe(ctx)
    if action == "send":
        return _send(ctx, normalized)
    if action == "test_connection":
        return _test_connection(ctx, normalized)
    return {"ok": False, "error": f"unsupported action: {action}"}


def _smtp_configuration(ctx) -> SmtpConfiguration | None:
    """从插件设置构建 SMTP 连接配置，端口或类型非法时返回 None。"""
    try:
        return SmtpConfiguration(
            host=str(ctx.settings.get("host", "") or "").strip(),
            port=int(ctx.settings.get("port", 465) or 465),
            username=str(ctx.settings.get("username", "") or "").strip(),
            password_secret_ref=str(ctx.settings.get("password", "") or "").strip(),
            use_ssl=bool(ctx.settings.get("ssl", True)),
            starttls=bool(ctx.settings.get("starttls", True)),
            from_address=str(ctx.settings.get("from_address", "") or "").strip(),
            from_name=str(ctx.settings.get("from_name", "") or "").strip(),
            timeout_seconds=_timeout(ctx),
        )
    except (TypeError, ValueError):
        return None


def _describe(ctx):
    """返回邮件渠道的描述与配置状态。"""
    return {
        "id": "email",
        "name": "邮件",
        "plugin_id": "message-smtp",
        "description": "通过 SMTP 邮件发送系统消息（支持可视化邮件模板）。",
        "enabled": bool(ctx.settings.get("enabled", True)),
        "configured": _smtp_configuration(ctx) is not None,
        "order": 20,
        "icon": "mdi-email-fast-outline",
    }


def _send(ctx, payload):
    """逐收件人经系统 SMTP 服务发送邮件并汇总成败。"""
    if not bool(ctx.settings.get("enabled", True)):
        return {"ok": True, "skipped": True}
    configuration = _smtp_configuration(ctx)
    if configuration is None:
        return {"ok": False, "error": "missing smtp settings"}
    recipients = [item for item in (payload.get("recipients") or ()) if isinstance(item, Mapping) and str(item.get("email") or "").strip()]
    if not recipients:
        return {"ok": True, "skipped": True}

    errors = []
    for recipient in recipients:
        try:
            result = ctx.smtp.send(configuration=configuration, message=_smtp_message(ctx, payload, recipient))
        except Exception:
            errors.append(str(recipient["email"]))
            continue
        if not result.ok:
            errors.append(str(recipient["email"]))
    return {"ok": not errors, "sent": len(recipients) - len(errors), **({"error": "smtp delivery failed"} if errors else {})}


def _test_connection(ctx, payload):
    """测试 SMTP 服务器连通性并向指定收件人发送测试邮件。"""
    configuration = _smtp_configuration(ctx)
    recipient = str(payload.get("recipient") or "").strip()
    if configuration is None or not recipient:
        return {"ok": False, "message": "missing smtp settings or recipient"}
    try:
        result = ctx.smtp.test_connection(configuration=configuration, recipient=recipient)
    except Exception:
        return {"ok": False, "message": "SMTP 连接测试失败"}
    return {"ok": result.ok, "message": result.message}


def _smtp_message(ctx, payload, recipient) -> SmtpMessage:
    """构造含收件人、主题与 HTML 正文的邮件消息。"""
    message = payload.get("message") if isinstance(payload.get("message"), Mapping) else {}
    site = payload.get("site") if isinstance(payload.get("site"), Mapping) else {}
    template_ctx = payload.get("template") if isinstance(payload.get("template"), Mapping) else {}
    values = {
        "site_name": site.get("name") or "Tenon",
        "title": template_ctx.get("rendered_title") or message.get("title") or "",
        "content": template_ctx.get("rendered_content") or message.get("content") or "",
    }
    if template_ctx.get("rendered_title"):
        subject = str(template_ctx.get("rendered_title"))
    else:
        template = str(ctx.settings.get("subject_template", "") or "【{site_name}】{title}")
        subject = _safe_render(template, values)
    return SmtpMessage(
        to=str(recipient["email"]).strip(),
        subject=subject,
        html=_render_html(payload, recipient, template_ctx),
    )


def _render_html(payload, recipient, template_ctx=None):
    """渲染 HTML 邮件正文：优先预编译模板，否则用默认模板并转义内容。"""
    template_ctx = template_ctx if isinstance(template_ctx, Mapping) else {}
    precompiled = str(template_ctx.get("rendered_html") or "").strip()
    if precompiled:
        return precompiled

    message = payload.get("message") if isinstance(payload.get("message"), Mapping) else {}
    site = payload.get("site") if isinstance(payload.get("site"), Mapping) else {}
    raw_content = str(template_ctx.get("rendered_content") or message.get("content") or "")
    content = html.escape(raw_content, quote=True).replace("\n", "<br>").replace("\t", "&nbsp;&nbsp;&nbsp;&nbsp;").replace(" ", "&nbsp;").replace("\r", "")
    site_url = str(site.get("url") or "").strip().rstrip("/")
    link_url = str(message.get("link_url") or "").strip()
    action_button = ""
    if site_url and link_url.startswith("/"):
        action_url = html.escape(f"{site_url}{link_url}", quote=True)
        link_label = html.escape(str(message.get("link_label") or "查看详情"), quote=True)
        action_button = (
            f'<div style="margin-top:20px;"><a href="{action_url}" target="_blank" '
            f'style="display:inline-block;padding:10px 20px;background:#1867C0;color:#FFFFFF;'
            f'font-size:14px;font-weight:600;text-decoration:none;border-radius:8px;">{link_label}</a></div>'
        )
    return DEFAULT_HTML_TEMPLATE.format(
        site_name=html.escape(str(site.get("name") or "Tenon"), quote=True),
        title=html.escape(str(message.get("title") or ""), quote=True),
        content=content,
        name=html.escape(str(recipient.get("display_name") or recipient.get("username") or ""), quote=True),
        action_button=action_button,
        year=datetime.now(timezone.utc).year,
    )


def _timeout(ctx):
    """读取请求超时秒数，限制在 1-30 秒，非法配置回退 5 秒。"""
    try:
        return max(1, min(30, int(ctx.settings.get("timeout_seconds", 5))))
    except (TypeError, ValueError):
        return 5
