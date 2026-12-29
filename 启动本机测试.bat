@echo off
cd /d "%~dp0"
if "%QA_PORT%"=="" set "QA_PORT=8010"
if not exist "data" mkdir "data"

set "HC="
for /f %%c in ('curl -s -m 2 -o nul -w "%%{http_code}" http://127.0.0.1:%QA_PORT%/healthz 2^>nul') do set "HC=%%c"
if "%HC%"=="200" (
  echo  服务已在运行，正在打开浏览器: http://127.0.0.1:%QA_PORT%
  start "" "http://127.0.0.1:%QA_PORT%"
  timeout /t 3 /nobreak >nul
  exit /b 0
)

set "PY="
for /f "delims=" %%i in ('where python 2^>nul') do (
  if not defined PY echo %%i | findstr /i "WindowsApps" >nul || set "PY=%%i"
)
if not defined PY (
  for /d %%d in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*") do (
    if not defined PY if exist "%%d\python\python.exe" set "PY=%%d\python\python.exe"
  )
)
if not defined PY (
  echo  [错误] 本机没有找到可用的 Python，请先安装 Python 3.10+ 后重试。
  pause
  exit /b 1
)

echo.
echo  ============================================================
echo   侨安已售公司信息管理系统 - 本机测试
echo   访问地址: http://127.0.0.1:%QA_PORT%
echo   管理端账号: admin / admin123    客户端账号: client / client123
echo   关闭本窗口即停止服务
echo  ============================================================
echo.
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:%QA_PORT%"
"%PY%" main.py
pause