@echo off
chcp 65001 >nul
title FAIRY-DESK + Claude Code

echo.
echo   ╔═══════════════════════════════════════════╗
echo   ║      🧿 FAIRY-DESK + Claude Code          ║
echo   ║         启动脚本 v1.0.0                   ║
echo   ╚═══════════════════════════════════════════╝
echo.

:: 检查 Node.js
where node >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo ❌ Node.js 未安装
    echo 请先安装 Node.js: https://nodejs.org/
    pause
    exit /b 1
)

:: 检查 Python
where python >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo ❌ Python 未安装
    pause
    exit /b 1
)

:: 检查 claude CLI
where claude >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo ⚠️  Claude Code CLI 未安装
    echo 安装命令: irm https://claude.ai/install.ps1 ^| iex
    echo.
    set /p SKIP_CLAUDE="是否继续启动 FAIRY-DESK（不含 Claude Code）? [y/N] "
    if /i not "%SKIP_CLAUDE%"=="y" exit /b 1
    set SKIP_CLAUDE=1
)

:: 获取脚本目录
cd /d "%~dp0"

:: 从 config.json 读取实际端口，避免脚本提示的地址与配置不同步
:: （曾经脚本写 8080、配置是 38080，导致照提示访问打不开）
:: 这里用临时文件而非 for /f + 反引号：反引号内需转义重定向符，
:: 且 python 单行代码中的括号会被 cmd 的括号配对逻辑误解析
set "FAIRY_PORT="
python -c "import json; c = json.load(open('config.json')); print(c.get('server', {}).get('port', ''))" > "%TEMP%\fairy_port.txt" 2>nul
if exist "%TEMP%\fairy_port.txt" (
    set /p FAIRY_PORT=<"%TEMP%\fairy_port.txt"
    del "%TEMP%\fairy_port.txt" >nul 2>nul
)
echo %FAIRY_PORT%| findstr /r /c:"^[0-9][0-9]*$" >nul 2>nul
if errorlevel 1 (
    set "FAIRY_PORT=38080"
    echo ⚠️  无法从 config.json 读取端口，按默认值 38080 显示
)

:: 启动 claude-code-web
if not defined SKIP_CLAUDE (
    echo ▶ 启动 claude-code-web...
    start "Claude Code Web" /min cmd /c "npx claude-code-web --port 3000"
    echo ✓ claude-code-web 已启动
    echo   地址: http://localhost:3000
    echo.
    timeout /t 3 /nobreak >nul
)

:: 安装 Python 依赖
if not exist "venv" (
    echo ▶ 创建 Python 虚拟环境...
    python -m venv venv
)

echo ▶ 安装 Python 依赖...
call venv\Scripts\activate.bat
pip install -q -r requirements.txt

:: 启动 FAIRY-DESK
echo ▶ 启动 FAIRY-DESK...
echo.
echo ═══════════════════════════════════════════
echo ✓ 服务已启动
echo ═══════════════════════════════════════════
echo.
echo   FAIRY-DESK:       http://localhost:%FAIRY_PORT%
echo   三联屏预览:       http://localhost:%FAIRY_PORT%/preview
if not defined SKIP_CLAUDE (
    echo   Claude Code Web:  http://localhost:3000
)
echo.
echo 按 Ctrl+C 停止 FAIRY-DESK
echo.

:: 启动 FAIRY-DESK（前台）
python app.py

:: 停止 claude-code-web
if not defined SKIP_CLAUDE (
    taskkill /FI "WINDOWTITLE eq Claude Code Web" /F >nul 2>nul
)

echo.
echo ✓ 已停止
pause
