Failai:
- bot.py
- Dockerfile
- requirements.txt

TOKEN:
- Saugu per ENV:
  Windows (PowerShell):  $env:DISCORD_TOKEN="tavo_tokenas"
  Linux/macOS:           export DISCORD_TOKEN="tavo_tokenas"

Docker:
  docker build -t arbata-bot .
  docker run -e DISCORD_TOKEN="tavo_tokenas" arbata-bot
