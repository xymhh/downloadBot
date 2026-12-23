# downloadBot

TG 私人频道媒体存档机器人：把抖音等链接解析成无水印视频存进私人频道。

- 单容器：Python bot + 本地 Telegram Bot API（单文件上限 2GB）
- WebUI 设置页填 Bot Token / 频道 ID / API ID / API Hash，首次访问设管理密码
- 下载目录挂载到 `/downloads`

运行：`docker compose up -d --build`，打开 `http://localhost:18099` 完成设置。
