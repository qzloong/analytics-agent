@echo off
chcp 65001 >nul
REM ============================================
REM  智能问数项目 - 笔记本环境一键安装（Windows）
REM  用法：双击运行，或在 VS Code 终端执行 setup.bat
REM  前提：已装 Python 3.13（命令行能跑 python --version）
REM ============================================
cd /d "%~dp0"

echo [1/4] 检查 Python...
python --version
if errorlevel 1 (
    echo [错误] 没找到 python，请先安装 Python 3.13 并勾选 Add to PATH
    pause
    exit /b 1
)

echo.
echo [2/4] 创建虚拟环境 .venv ...
if not exist ".venv" (
    python -m venv .venv
) else (
    echo .venv 已存在，跳过创建
)

echo.
echo [3/4] 升级 pip 并安装依赖（约 2-5 分钟，mcp 走官方源）...
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.org/simple
if errorlevel 1 (
    echo [错误] 依赖安装失败，看上面报错
    pause
    exit /b 1
)

echo.
echo [4/4] 检查 .env ...
if not exist ".env" (
    if exist ".env.example" (
        copy ".env.example" ".env" >nul
        echo 已从 .env.example 生成 .env —— 请打开 .env 填入真实 key！
    )
) else (
    echo .env 已存在
)

echo.
echo ============================================
echo  完成！验证一下：
echo    .venv\Scripts\python.exe -c "import langgraph, mcp, fastapi; print('OK')"
echo  然后确认 .env 里 DEEPSEEK_API_KEY / SILICONFLOW_API_KEY 已填真实值
echo ============================================
pause
