@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "PY_CMD="
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -c "import boardbringup" >nul 2>nul
    if not errorlevel 1 set "PY_CMD="%~dp0.venv\Scripts\python.exe""
)
if not defined PY_CMD (
    where python >nul 2>nul
    if not errorlevel 1 (
        python -c "import boardbringup" >nul 2>nul
        if not errorlevel 1 set "PY_CMD=python"
    )
)
if not defined PY_CMD (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -c "import boardbringup" >nul 2>nul
        if not errorlevel 1 set "PY_CMD=py -3"
    )
)

if not defined PY_CMD goto not_found

echo 正在启动 BoardBringup 本地工作台，请在浏览器中使用；关闭此窗口或点击页面退出按钮即可停止服务。
%PY_CMD% -m boardbringup ui %*
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo BoardBringup 启动或运行异常（退出码 %EXIT_CODE%），请查看上方错误信息。
    pause
)
exit /b %EXIT_CODE%

:not_found
echo 未找到可用的 Python 环境或 BoardBringup 尚未安装。
echo 请安装 Python 3.11 或更新版本，并在项目环境中安装 BoardBringup。
echo 本启动器不会自动联网安装依赖。
pause
exit /b 1
