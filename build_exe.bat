@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo ============================================================
echo   DONG GOI ProductScout.exe (chi can chay 1 lan)
echo ============================================================

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY goto :nopython

%PY% -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)"
if errorlevel 1 goto :oldpython

if not exist ".build-venv\Scripts\python.exe" (
  echo [1/4] Tao moi truong Python rieng...
  %PY% -m venv .build-venv || goto :fail
)
set "VPY=.build-venv\Scripts\python.exe"

echo [2/4] Cai thu vien...
"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -r requirements.txt pyinstaller || goto :fail

echo [3/4] Kiem thu...
"%VPY%" -m pytest -q || goto :fail

echo [4/4] Dong goi .exe...
"%VPY%" -m PyInstaller --noconfirm --clean --onefile --name ProductScout --icon assets\icon.ico ^
  --add-data "config.example.toml;." --add-data "sample_data;sample_data" --add-data "input;input" --collect-data tzdata ^
  app.py || goto :fail

copy /y dist\ProductScout.exe ProductScout.exe >nul
echo.
echo XONG! File ProductScout.exe nam ngay trong thu muc nay.
echo Bam dup ProductScout.exe de mo ung dung.
pause
exit /b 0

:nopython
echo Chua co Python 3.11+. Dang thu cai bang winget...
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
echo Cai xong hay DONG cua so nay va chay lai build_exe.bat.
echo (Neu winget khong co: tai Python tai https://www.python.org/downloads/ va tick "Add python.exe to PATH")
pause
exit /b 1

:oldpython
echo Phien ban Python qua cu, can 3.11 tro len: https://www.python.org/downloads/
pause
exit /b 1

:fail
echo.
echo CO LOI khi dong goi - xem thong bao phia tren.
pause
exit /b 1
