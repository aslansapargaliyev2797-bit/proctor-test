#!/usr/bin/env bash
# Запуск приложения + автоматическая публичная ссылка (туннель Cloudflare, только для демо).
# Отключить публичную ссылку:  PUBLIC_LINK=0 bash start.sh
cd "$(dirname "$0")"
PORT="${PORT:-5000}"
mkdir -p data .tools
rm -f data/public_url.txt
pkill -f "cloudflared tunnel" 2>/dev/null
# ---- библиотеки: ставим с повторами, показываем, что происходит
if python -c "import flask, flask_sock, openpyxl, docx, PIL" 2>/dev/null; then
  echo ">>> Библиотеки уже установлены."
else
  echo ">>> Устанавливаю библиотеки (при медленной сети это может занять несколько минут)..."
  # python-docx и Pillow лежат в папке wheels — ставятся без интернета
  pip install --disable-pip-version-check --no-index --find-links wheels python-docx Pillow 2>&1 \
    | grep --line-buffered -E "Successfully installed|already satisfied" | sed 's/^/    /'
  for attempt in 1 2 3; do
    if pip install --disable-pip-version-check --find-links wheels --timeout 60 --retries 10 -r requirements.txt \
         2>&1 | grep --line-buffered -E "Successfully installed|already satisfied|ERROR|Retrying" | sed 's/^/    /'; then :; fi
    if python -c "import flask, flask_sock, openpyxl, docx, PIL" 2>/dev/null; then
      echo ">>> Библиотеки установлены."
      break
    fi
    echo ">>> Попытка $attempt не удалась (сеть). Пробую ещё раз через 10 секунд..."
    sleep 10
  done
  if ! python -c "import flask, flask_sock, openpyxl" 2>/dev/null; then
    echo ">>> ОШИБКА: не установлены основные библиотеки — приложение не запустится."
    echo ">>> Проверьте интернет и повторите: bash start.sh"
    exit 1
  fi
  python -c "import docx" 2>/dev/null || echo ">>> Внимание: без python-docx не будет протокола Word (остальное работает)."
  python -c "import PIL" 2>/dev/null || echo ">>> Внимание: без Pillow картинки сохраняются без сжатия (остальное работает)."
fi

if [ "${PUBLIC_LINK:-1}" = "1" ]; then
  # испорченный (недокачанный) файл — удалить и скачать заново
  if [ -f .tools/cloudflared ] && ! .tools/cloudflared --version >/dev/null 2>&1; then rm -f .tools/cloudflared; fi
  if [ ! -x .tools/cloudflared ]; then
    echo ">>> Скачиваю программу для публичной ссылки (только первый раз)..."
    curl -sL --retry 5 --retry-delay 3 -o .tools/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 \
      && chmod +x .tools/cloudflared
  fi
  if [ -x .tools/cloudflared ]; then
    .tools/cloudflared tunnel --no-autoupdate --url "http://localhost:$PORT" > data/tunnel.log 2>&1 &
    TUNNEL_PID=$!
    trap 'kill $TUNNEL_PID 2>/dev/null' EXIT
    echo ">>> Получаю публичную ссылку (до 90 секунд), приложение тем временем запускается..."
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
      echo ">>> Публичную ссылку получить не удалось (сеть). Работает ссылка из вкладки «Порты»; для публичной перезапустите: Ctrl+C, затем bash start.sh"
    ) &
  else
    echo ">>> Не удалось скачать программу для публичной ссылки. Работает только ссылка из вкладки «Порты»."
  fi
fi

echo ">>> Запускаю приложение..."
python app.py
