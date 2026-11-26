@echo off
REM ============================================================
REM  Network Incident Diagnosis Assistant (Team InfraPulse)
REM  One-command start: installs dependencies if needed, then
REM  starts the REST API on http://127.0.0.1:8088
REM  Swagger UI: http://127.0.0.1:8088/docs
REM  v2: if ANYTHING fails, the window stays open and shows the
REM  error - it never closes instantly. No interactive input is
REM  needed to start the app.
REM ============================================================
setlocal
cd /d "%~dp0"
title Network Incident Diagnosis Assistant

REM --- pick a Python launcher (pre-built 3.13 first) ---
set "PY="
py -3.13 --version >nul 2>nul && set "PY=py -3.13"
if not defined PY (
  python --version >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [run.bat] ERROR: Python was not found on this machine.
  echo [run.bat] Install Python 3.13, or run the app from an activated venv.
  goto hold
)

REM --- create the venv if missing ---
if not exist .venv (
  echo [run.bat] creating virtual environment .venv ...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo [run.bat] ERROR: could not create .venv - read the message above.
    goto hold
  )
)

call .venv\Scripts\activate.bat
if errorlevel 1 (
  echo [run.bat] ERROR: could not activate .venv - is .venv\Scripts\activate.bat present?
  goto hold
)

REM --- install dependencies (errors are shown, not hidden) ---
echo [run.bat] installing dependencies if needed ...
python -m pip install --quiet -r requirements.txt
if errorlevel 1 (
  echo [run.bat] ERROR: pip install failed. Check internet access, then run:
  echo [run.bat]   python -m pip install -r requirements.txt
  goto hold
)

python -c "import dotenv, fastapi, uvicorn" 2>nul
if errorlevel 1 (
  echo [run.bat] ERROR: dependencies missing in .venv. Run this window's command:
  echo [run.bat]   python -m pip install -r requirements.txt
  goto hold
)

REM --- create .env from the example if missing ---
if not exist .env (
  copy .env.example .env >nul
  echo [run.bat] .env created from .env.example.
  echo [run.bat] NOTE: paste your assigned OPENAI_API_KEY into .env for live LLM calls.
  echo [run.bat] Until then the API runs in deterministic fallback mode.
)

REM --- refuse to start if another API instance already owns port 8088 ---
netstat -ano | findstr ":8088" | findstr "LISTENING" >nul 2>nul
if errorlevel 1 goto port_free
echo [run.bat] ERROR: port 8088 is already in use (WinError 10048).
echo [run.bat] Another copy of this API is still running in another window.
echo [run.bat] Close that window (press Ctrl+C there), or kill the process below:
netstat -ano | findstr ":8088" | findstr "LISTENING"
echo [run.bat] To kill it, run:  taskkill /F /PID ^<last number above^>
echo.
goto hold
:port_free

echo [run.bat] starting REST API: http://127.0.0.1:8088  (Swagger UI: /docs)
echo [run.bat] press Ctrl+C to stop. The window stays open after the server exits.
python -m uvicorn server:app --host 127.0.0.1 --port 8088

:hold
echo.
echo [run.bat] stopped. Read any error above, then press a key to close.
pause >nul
endlocal
