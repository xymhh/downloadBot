FROM aiogram/telegram-bot-api:latest
RUN apk add --no-cache python3 py3-pip ffmpeg nodejs \
 && pip install --no-cache-dir --break-system-packages -U yt-dlp
WORKDIR /app
ENTRYPOINT []
CMD ["python3", "bot.py"]
