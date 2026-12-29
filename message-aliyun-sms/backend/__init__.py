"""阿里云短信消息渠道插件后端。

通过 message_channel Hook 提供渠道描述与发送能力：按阿里云 RPC 签名
规范（HMAC-SHA1）调用 SendSms API，向收件人手机号或全局兜底号码投递
模板短信。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from urllib.parse import quote
from uuid import uuid4

from src.plugin_sdk import Plugin


plugin = Plugin("message-aliyun-sms")
ALIYUN_SMS_EGRESS = "aliyun_sms_api"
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
    ctx.log.info("阿里云短信消息渠道插件已加载")


@plugin.lifecycle("unload")
def on_unload(ctx):
    """插件卸载时记录日志。"""
    ctx.log.info("阿里云短信消息渠道插件已卸载")


@plugin.plugin_hook("message_channel", description="提供阿里云短信消息渠道描述和发送能力。")
def message_channel(ctx, payload=None, **_kwargs):
    """按 action 分发渠道描述或短信发送请求。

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
    """返回阿里云短信渠道的描述与配置状态。"""
    enabled = bool(ctx.settings.get("enabled", True))
    configured = all([
        str(ctx.settings.get("access_key_id", "") or "").strip(),
        str(ctx.settings.get("access_key_secret", "") or "").strip(),
        str(ctx.settings.get("sign_name", "") or "").strip(),
        str(ctx.settings.get("template_code", "") or "").strip(),
    ])
    return {
        "id": "aliyun_sms",
        "name": "阿里云短信",
        "plugin_id": "message-aliyun-sms",
        "description": "通过阿里云短信 SendSms API 发送消息（优先按收件人手机号与场景模板 ID 投递）。",
        "enabled": enabled,
        "configured": bool(configured),
        "order": 130,
        "icon": "mdi-cellphone-message",
    }


def _send(ctx, payload):
    """签名并调用阿里云 SendSms API 发送模板短信。"""
    if not bool(ctx.settings.get("enabled", True)):
        return {"ok": True, "skipped": True}
    phones = _resolve_target_phones(ctx, payload)
    if not phones:
        return {"ok": False, "error": "missing aliyun sms phone_numbers"}

    template_ctx = payload.get("template") if isinstance(payload.get("template"), Mapping) else {}
    sign_name = str(template_ctx.get("sign_name") or ctx.settings.get("sign_name", "") or "").strip()
    template_code = str(template_ctx.get("external_template_code") or ctx.settings.get("template_code", "") or "").strip()

    required = {
        "AccessKeyId": str(ctx.settings.get("access_key_id", "") or "").strip(),
        "SignName": sign_name,
        "TemplateCode": template_code,
    }
    access_key_secret = str(ctx.settings.get("access_key_secret", "") or "").strip()
    if not all(required.values()) or not access_key_secret:
        return {"ok": False, "error": "missing aliyun sms credentials or template settings"}

    params = {
        "Action": "SendSms",
        "Format": "JSON",
        "Version": "2017-05-25",
        "RegionId": "cn-hangzhou",
        "SignatureMethod": "HMAC-SHA1",
        "SignatureNonce": str(uuid4()),
        "SignatureVersion": "1.0",
        "Timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "PhoneNumbers": ",".join(phones),
        "TemplateParam": json.dumps(_template_params(ctx, payload), ensure_ascii=False),
        **required,
    }
    params["Signature"] = _signature(params, access_key_secret)
    endpoint = str(ctx.settings.get("endpoint", "") or "https://dysmsapi.aliyuncs.com").strip()
    response = ctx.network.get(ALIYUN_SMS_EGRESS, url=endpoint, params=params, timeout=_timeout(ctx))
    if response.status_code >= 400:
        return {"ok": False, "error": f"aliyun sms http {response.status_code}"}
    try:
        data = response.json()
    except Exception:
        data = {}
    if data.get("Code") != "OK":
        return {"ok": False, "error": str(data.get("Message") or data)}
    return {"ok": True, "request_id": data.get("RequestId")}


def _template_params(ctx, payload):
    """组装模板参数：优先场景预设，否则解析 JSON 配置并渲染占位符。"""
    template_ctx = payload.get("template") if isinstance(payload.get("template"), Mapping) else {}
    preset_params = template_ctx.get("template_params")
    if isinstance(preset_params, Mapping) and preset_params:
        return dict(preset_params)

    raw = str(ctx.settings.get("template_param_json", "") or "{}")
    try:
        params = json.loads(raw)
    except Exception:
        params = {}
    if not isinstance(params, dict):
        params = {}
    message = payload.get("message") if isinstance(payload.get("message"), Mapping) else {}
    site = payload.get("site") if isinstance(payload.get("site"), Mapping) else {}
    tpl_vars = template_ctx.get("variables") if isinstance(template_ctx.get("variables"), Mapping) else {}
    values = {
        "site_name": site.get("name") or "",
        "site_url": site.get("url") or "",
        "title": message.get("title") or "",
        "content": message.get("content") or "",
        "category": message.get("category") or "",
        "level": message.get("level") or "info",
        "recipient_count": len(payload.get("recipients") or []),
        **tpl_vars,
    }
    rendered = {}
    for key, value in params.items():
        if isinstance(value, str):
            rendered[key] = _safe_render(value, values)
        else:
            rendered[key] = value
    return rendered


def _resolve_target_phones(ctx, payload):
    """优先使用收件人资料中的手机号（去重），若为空则回退插件全局兜底 phone_numbers。"""
    recipient_phones: list[str] = []
    seen: set[str] = set()
    for item in payload.get("recipients") or ():
        if not isinstance(item, Mapping):
            continue
        phone = str(item.get("phone") or "").strip()
        if phone and phone not in seen:
            seen.add(phone)
            recipient_phones.append(phone)
    if recipient_phones:
        return recipient_phones
    return _phone_numbers(ctx)


def _phone_numbers(ctx):
    """解析全局兜底手机号配置为去空白的列表。"""
    raw = str(ctx.settings.get("phone_numbers", "") or "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def _percent_encode(value):
    """按阿里云规范做百分号编码（保留 ~）。"""
    return quote(str(value), safe="~")


def _signature(params, access_key_secret):
    """按阿里云 RPC 规范计算 HMAC-SHA1 请求签名。"""
    canonical = "&".join(f"{_percent_encode(key)}={_percent_encode(params[key])}" for key in sorted(params))
    string_to_sign = "GET&%2F&" + _percent_encode(canonical)
    digest = hmac.new((access_key_secret + "&").encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("utf-8")


def _timeout(ctx):
    """读取请求超时秒数，限制在 1-30 秒，异常时回退 5 秒。"""
    try:
        return max(1, min(30, int(ctx.settings.get("timeout_seconds", 5))))
    except Exception:
        return 5
