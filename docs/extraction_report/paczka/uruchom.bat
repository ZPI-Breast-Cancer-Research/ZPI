@echo off
rem Wszystkie opcje trafiaja do study-run, np.: uruchom.bat --limit 2 --out proba
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONUNBUFFERED=1
if exist .venv\Scripts\python.exe goto ready
set PY=
py -3.12 -c "" >nul 2>&1 && set PY=py -3.12
if not defined PY py -3.11 -c "" >nul 2>&1 && set PY=py -3.11
if not defined PY python -c "import sys; sys.exit(sys.version_info[:2] not in ((3,11),(3,12)))" >nul 2>&1 && set PY=python
if not defined PY (
  echo Brak Pythona 3.11 lub 3.12. Zainstaluj go z https://www.python.org/downloads/
  pause
  exit /b 1
)
%PY% -m venv .venv || goto failed
:ready
set PIP=.venv\Scripts\python -m pip install --disable-pip-version-check -r requirements.txt
%PIP% --retries 0 2>nul && goto installed
echo Druga proba, z certyfikatami systemu...
.venv\Scripts\python certyfikaty.py .venv\ca.pem || goto failed
%PIP% --cert .venv\ca.pem || goto failed
:installed
.venv\Scripts\python -m workers.extraction study-models || goto failed
.venv\Scripts\python -m workers.extraction study-run --data-root data --out wyniki %* || goto failed
echo.
echo GOTOWE. Raport: raport.md w folderze raport. Odeslij folder wyniki, zaszyfrowany (patrz CZYTAJ_NAJPIERW.md).
pause
exit /b 0
:failed
echo.
echo Przerwane - powod jest wyzej. Po poprawieniu uruchom ten sam plik; gotowe opisy sie nie powtorza.
pause
exit /b 1
