FROM aiogram/telegram-bot-api:latest
RUN apk add --no-cache python3
WORKDIR /app
ENTRYPOINT []
CMD ["python3", "bot.py"]
