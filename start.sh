#!/usr/bin/env bash
# Запуск приложения + автоматическая публичная ссылка (туннель Cloudflare, только для демо).
# Отключить публичную ссылку:  PUBLIC_LINK=0 bash start.sh
cd "$(dirname "$0")"
PORT="${PORT:-5000}"
mkdir -p data .tools
rm -f data/public_url.txt
pkill -f "cloudflared tunnel" 2>/dev/null
pip install -q -r requirements.txt 2>/dev/null

if [ "${PUBLIC_LINK:-1}" = "1" ]; then
  if [ ! -x .tools/cloudflared ]; then
    echo ">>> Скачиваю программу для публичной ссылки (только первый раз)..."
    curl -sL -o .tools/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 \
      && chmod +x .tools/cloudflared
  fi
  if [ -x .tools/cloudflared ]; then
    .tools/cloudflared tunnel --no-autoupdate --url "http://localhost:$PORT" > data/tunnel.log 2>&1 &
    TUNNEL_PID=$!
    trap 'kill $TUNNEL_PID 2>/dev/null' EXIT
    (
      for i in $(seq 1 90); do
        URL=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' data/tunnel.log 2>/dev/null | grep -v '//api\.' | head -1)
        if [ -n "$URL" ]; then
          echo "$URL" > data/public_url.txt
          echo
          echo "=================================================================="
          echo "  ПУБЛИЧНАЯ ССЫЛКА — открывается без входа в GitHub:"
          echo
          echo "  Проверяющий:  $URL/admin"
          echo
          echo "  Ссылки тестов для работников будут с этим адресом."
          echo "  Адрес меняется при каждом запуске."
          echo "=================================================================="
          echo
          exit 0
        fi
        sleep 1
      done
      echo ">>> Публичную ссылку получить не удалось. Работает только ссылка из вкладки «Порты»."
    ) &
  else
    echo ">>> Не удалось скачать программу для публичной ссылки. Работает только ссылка из вкладки «Порты»."
  fi
fi

python app.py
