@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/2] 检查/安装 PyInstaller ...
py -m pip install pyinstaller --no-warn-script-location -i https://mirrors.aliyun.com/pypi/simple/
echo [2/2] 打包为单文件 exe ...
py -m PyInstaller --noconfirm --clean --onefile --console --name YuangiDaka --paths vendor --add-data "app/templates;templates" --add-data "app/static;static" --add-data "app/ai_config.json;." app/app.py
echo.
echo 完成！输出在 dist\YuangiDaka.exe
echo 请重命名为 元气打卡-v1.2.0.exe（版本号与 app.py 里的 APP_VERSION 保持一致）
pause
