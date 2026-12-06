import importlib.util
from pathlib import Path
from types import SimpleNamespace

import yaml

from src.plugin_sdk.system.smtp import SmtpResult


ROOT = Path(__file__).resolve().parents[1]


def _backend():
    spec = importlib.util.spec_from_file_location("message_smtp_v3_backend", ROOT / "backend" / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _context(values, smtp):
    return SimpleNamespace(settings=SimpleNamespace(get=lambda key, default=None: values.get(key, default)), smtp=smtp)


def _settings():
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
    settings = _settings()
    settings["password"] = "plaintext-password"
    result = _backend().message_channel(_context(settings, SimpleNamespace()), {"action": "describe"})
    assert result["configured"] is False
