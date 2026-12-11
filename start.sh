#!/usr/bin/env bash
# Запуск приложения. В Codespaces дополнительно пробуем сделать порт публичным,
# чтобы ссылку для проверяемого мог открыть другой человек.
cd "$(dirname "$0")"
if [ -n "$CODESPACE_NAME" ]; then
  ( sleep 6; gh codespace ports visibility 5000:public -c "$CODESPACE_NAME" >/dev/null 2>&1 \
      && echo ">>> Порт 5000 сделан публичным" \
      || echo ">>> Сделайте порт публичным вручную: вкладка PORTS → правый клик по 5000 → Port Visibility → Public" ) &
fi
pip install -q -r requirements.txt 2>/dev/null
exec python app.py
