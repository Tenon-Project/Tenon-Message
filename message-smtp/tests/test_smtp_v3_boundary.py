"""SMTP 邮件渠道 v3 边界测试。

验证密码使用 Secret 引用而非明文、发送经系统 SMTP 服务完成，以及
非法配置时的未配置判定。
"""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import yaml

from src.plugin_sdk.system.smtp import SmtpResult


ROOT = Path(__file__).resolve().parents[1]


def _backend():
    """按文件路径加载 backend 模块，返回已执行的模块对象。"""
    spec = importlib.util.spec_from_file_location("message_smtp_v3_backend", ROOT / "backend" / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _context(values, smtp):
    """以给定配置与 SMTP 替身构造最小插件上下文。"""
    return SimpleNamespace(settings=SimpleNamespace(get=lambda key, default=None: values.get(key, default)), smtp=smtp)


def _settings():
    """返回一份完整合法的 SMTP 插件配置。"""
    return {
        "enabled": True,
        "host": "smtp.example.test",
        "port": 465,
        "username": "alerts@example.test",
        "password": "plugin-secret://message-smtp/settings/password",
        "ssl": True,
        "starttls": False,
        "from_address": "alerts@example.test",
        "from_name": "Tenon",
        "subject_template": "【{site_name}】{title}",
        "timeout_seconds": 5,
    }


def test_smtp_message_channel_uses_v3_secret_reference_and_fixed_system_port():
    """验证密码以 Secret 引用传递且配置对象不暴露明文密码。"""
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    source = (ROOT / "backend" / "__init__.py").read_text(encoding="utf-8")
    calls = []
    smtp = SimpleNamespace(send=lambda **kwargs: calls.append(kwargs) or SmtpResult(ok=True, message="sent"))

    result = _backend().message_channel(_context(_settings(), smtp), {
        "action": "send",
        "message": {"title": "告警", "content": "正文"},
        "site": {"name": "Tenon"},
        "recipients": [{"email": "ops@example.test", "display_name": "Ops"}],
    })

    assert manifest["api_version"] == 2
    assert manifest["sdk_version"] == "^3.0"
    assert manifest["settings"][4]["type"] == "secret"
    assert "src.apps.plugin.base" not in source
    assert result == {"ok": True, "sent": 1}
    assert calls[0]["configuration"].password_secret_ref == "plugin-secret://message-smtp/settings/password"
    assert not hasattr(calls[0]["configuration"], "password")


def test_smtp_message_channel_rejects_plaintext_or_missing_secret_reference():
    """验证明文密码配置时渠道判定为未配置。"""
    settings = _settings()
    settings["password"] = "plaintext-password"
    result = _backend().message_channel(_context(settings, SimpleNamespace()), {"action": "describe"})
    assert result["configured"] is False
