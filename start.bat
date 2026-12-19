@echo off
cd /d "%~dp0"
if not exist .venv (
  echo First run: setting up Python environment. This takes a minute...
  py -m venv .venv || python -m venv .venv
)
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
echo Lector is running at http://127.0.0.1:8791  (close this window to stop it)
start "" http://127.0.0.1:8791
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8791
pause
