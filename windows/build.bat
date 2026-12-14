@echo off
chcp 65001 >nul
rem DayCopy·比翼 Windows 双 exe 打包（在 Windows 上运行）v1.1.2 起 onedir
rem daycopy.exe 控制台版管 CLI（--help/--json 有输出）；daycopy-tray.exe 无窗口版管托盘常驻
rem B-04：onefile 每次启动解压到 %TEMP%\_MEI*，help 也要约 1 秒、负载下长尾；
rem onedir 双 exe 共用一份 _internal，启动只加载实际 import 的模块。
rem 前置：已装 Python 3.10+，勾选 Add to PATH
pip install pyinstaller pystray Pillow
pyinstaller --onedir --console --noupx --exclude-module tkinter --name daycopy --clean -y clipai_win.py
pyinstaller --onedir --noconsole --noupx --exclude-module tkinter --name daycopy-tray --clean -y clipai_win.py
copy /y dist\daycopy\daycopy.exe dist\daycopy-tray\daycopy.exe
echo.
echo 完成：dist\daycopy-tray\ 内 daycopy.exe + daycopy-tray.exe + _internal\ 三件同目录部署
echo 开机自启：daycopy autostart on
pause
