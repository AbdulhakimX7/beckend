#!/bin/sh
# Railway: bitta servisda ham sayt (gunicorn), ham Telegram bot ishlaydi.
set -e
python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py seed

if [ -n "$TELEGRAM_BOT_TOKEN" ]; then
  # Bot to'xtab qolsa 5 soniyadan keyin o'zi qayta ishga tushadi
  ( while true; do python manage.py runbot; echo "Bot to'xtadi, 5 soniyadan keyin qayta ishga tushadi"; sleep 5; done ) &
else
  echo "TELEGRAM_BOT_TOKEN yo'q: bot ishga tushirilmadi"
fi

exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8000} --workers 2
