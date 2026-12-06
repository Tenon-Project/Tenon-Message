# Tenon-Message

[Tenon](https://github.com/skyfsj/Tenon) 的内置消息通知渠道插件组，挂载于主仓 `src/plugins/message/`，负责将告警、审计和系统事件投递到外部渠道。

## 包含插件

| 插件 ID | 说明 |
|---|---|
| `message-smtp` | SMTP 邮件通知渠道（支持模板渲染与 HTML 正文） |
| `message-feishu` | 飞书机器人 Webhook 卡片通知 |
| `message-wecom` | 企业微信机器人通知 |
| `message-aliyun-sms` | 阿里云短信告警通知 |

## 开发与测试

插件通过主仓 `src/plugin_sdk` 接入消息中心事件流，测试需在 Tenon 主仓根目录下运行：

```bash
DJANGO_SETTINGS_MODULE=Tenon.settings DEBUG=True SKIP_READY_DB_ACCESS=1 \
  python3 -m pytest src/plugins/message/<plugin-id>/tests
```

## 许可证

源自原开源项目 ServerManager，本插件组全部源码统一采用 **GNU General Public License v3.0 (GPL-3.0)** 协议，详见 [LICENSE](./LICENSE)。
