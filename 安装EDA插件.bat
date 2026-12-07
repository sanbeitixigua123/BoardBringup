@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY_CMD="
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -B -c "import sys,boardbringup; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY_CMD="%~dp0.venv\Scripts\python.exe""
)
if not defined PY_CMD (
    where python >nul 2>nul
    if not errorlevel 1 (
        python -B -c "import sys,boardbringup; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
        if not errorlevel 1 set "PY_CMD=python"
    )
)
if not defined PY_CMD (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -B -c "import sys,boardbringup; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
        if not errorlevel 1 set "PY_CMD=py -3"
    )
)
if not defined PY_CMD goto not_found
echo 正在构建并校验 BoardBringup EDA 入口扩展，注册当前用户的唤起协议。
%PY_CMD% -B "%~dp0scripts\install_eext.py" %*
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" echo 安装入口失败，请查看上方错误信息。
echo 请在嘉立创 EDA 专业版中选择：设置 → 扩展 → 扩展管理器 → 加载扩展。
pause
exit /b %EXIT_CODE%
:not_found
echo 未找到已安装 BoardBringup 的 Python 3.11 或更新版本环境。
echo 本脚本不会联网安装依赖；请先完成项目安装，再重新运行。
pause
exit /b 1
