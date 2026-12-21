@echo off
cd /d "%~dp0"
if not exist venv python -m venv venv || goto err
call venv\Scripts\activate.bat
pip install -r requirements-local.txt || goto err
python manage.py makemigrations restapper || goto err
python manage.py migrate || goto err
python manage.py seed || goto err
start "Telegram bot" cmd /k python manage.py runbot
python manage.py runserver 0.0.0.0:8000
:err
echo.
echo Xatolik chiqdi bo^lsa, yuqoridagi matnni nusxalab yuboring.
pause
