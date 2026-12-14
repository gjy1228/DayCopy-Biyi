@echo off
chcp 65001 >nul
setlocal EnableExtensions
rem ClipAI Windows 一键安装：Ollama + 本地模型 + clipai-win 自启
rem 用法：双击运行；可选参数 install-windows.bat qwen3:4b 强制指定模型
rem --cloud：跳过 Ollama/模型下载，只装本体，装完跑 daycopy cloud 选云端服务商
rem 幂等：已装的 Ollama / 已拉的模型自动跳过，重复运行只补齐缺失项。
set "OLLAMA_API=http://127.0.0.1:11434"
set "no_proxy=localhost,127.0.0.1"
set "NO_PROXY=localhost,127.0.0.1"
set "SCRIPT_DIR=%~dp0"
set "MODEL=%~1"
set "NOPAUSE="
set "CLOUD="
if /i "%~1"=="--cloud" (set "MODEL=" & set "CLOUD=1")
if /i "%~2"=="--cloud" set "CLOUD=1"
if /i "%~1"=="/nopause" (set "MODEL=" & set "NOPAUSE=1")
if /i "%~2"=="/nopause" set "NOPAUSE=1"

echo.
echo === ClipAI 一键安装（复制英文自动翻译）===
if defined CLOUD echo 云端模式：跳过 Ollama 与模型下载，只装本体
if defined CLOUD goto :python_step

rem ---------- 1. Ollama ----------
echo.
echo ==^> 第1步：检查 Ollama
set "OLLAMA_BIN="
for /f "delims=" %%i in ('where ollama 2^>nul') do if not defined OLLAMA_BIN set "OLLAMA_BIN=%%i"
if not defined OLLAMA_BIN if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLLAMA_BIN=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if defined OLLAMA_BIN goto :ollama_ok

echo 没装 Ollama，正在安装（官方源）...
where winget >nul 2>nul
if not errorlevel 1 (
  winget install --id Ollama.Ollama -e --accept-package-agreements --accept-source-agreements
) else (
  echo 没找到 winget，改从官网下载安装包...
  powershell -NoProfile -Command "Invoke-WebRequest 'https://ollama.com/download/OllamaSetup.exe' -OutFile \"$env:TEMP\OllamaSetup.exe\""
  if exist "%TEMP%\OllamaSetup.exe" start /wait "" "%TEMP%\OllamaSetup.exe"
)
for /f "delims=" %%i in ('where ollama 2^>nul') do if not defined OLLAMA_BIN set "OLLAMA_BIN=%%i"
if not defined OLLAMA_BIN if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLLAMA_BIN=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if not defined OLLAMA_BIN (
  echo [失败] Ollama 没装上：请手动去 ollama.com 下载安装，装完重新双击本脚本
  goto :fail
)
:ollama_ok
echo [完成] Ollama：%OLLAMA_BIN%

rem ---------- 2. 按显存选模型 ----------
if defined MODEL goto :model_chosen
set "VRAM_MB=0"
where nvidia-smi >nul 2>nul
if not errorlevel 1 for /f "delims=" %%v in ('nvidia-smi --query-gpu=memory.total --format^=csv^,noheader^,nounits 2^>nul') do set "VRAM_MB=%%v"
if %VRAM_MB% GEQ 7500 (set "MODEL=qwen3:8b") else (set "MODEL=qwen3:4b")
echo 检测显存 %VRAM_MB% MB，选用模型 %MODEL%（无独显/小显存用4b，8GB以上用8b）
:model_chosen

rem ---------- 3. 启动 Ollama 服务 ----------
echo.
echo ==^> 第2步：启动 Ollama 服务
call :api_up
if not errorlevel 1 goto :api_ok
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
call :wait_api
if not errorlevel 1 goto :api_ok
powershell -NoProfile -Command "Start-Process '%OLLAMA_BIN%' -ArgumentList 'serve' -WindowStyle Hidden"
call :wait_api
if errorlevel 1 (
  echo [失败] Ollama 服务启动失败：手动打开 Ollama 后重新双击本脚本
  goto :fail
)
:api_ok
echo [完成] Ollama 服务已运行

rem ---------- 4. 下载模型 ----------
echo.
echo ==^> 第3步：下载模型 %MODEL%（已有则跳过）
"%OLLAMA_BIN%" list 2>nul | findstr /b /c:"%MODEL%" >nul
if not errorlevel 1 (
  echo [完成] 模型 %MODEL% 已下载，跳过
  goto :model_ok
)
echo 开始拉取（4b约2.5GB，8b约5.2GB，断了重新双击本脚本可续）...
"%OLLAMA_BIN%" pull %MODEL%
if errorlevel 1 "%OLLAMA_BIN%" pull %MODEL%
if errorlevel 1 (
  echo [失败] 模型下载失败：检查网络后重新双击本脚本即可续拉
  goto :fail
)
echo [完成] 模型 %MODEL% 下载完成
:model_ok

:python_step
rem ---------- 5. Python ----------
echo.
echo ==^> 第4步：检查 Python（ClipAI 监听程序需要）
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if defined PY goto :py_ok
where winget >nul 2>nul
if errorlevel 1 (
  echo [失败] 没装 Python 且没有 winget：请去 python.org 安装 Python 3.12（勾选 Add to PATH），再重新双击本脚本
  goto :fail
)
echo 没装 Python，正在用 winget 安装...
winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo [提示] Python 刚装完需重开窗口生效：请关掉本窗口，重新双击本脚本
  goto :fail
)
:py_ok
echo [完成] Python：%PY%
rem 托盘图标可选依赖，装不上不影响监听（自动退回后台模式）
%PY% -m pip install --quiet --user pystray Pillow >nul 2>nul

rem ---------- 6. 安装 ClipAI ----------
echo.
echo ==^> 第5步：安装 ClipAI 监听并设开机自启
set "SRC="
if exist "%SCRIPT_DIR%windows\clipai_win.py" set "SRC=%SCRIPT_DIR%windows\clipai_win.py"
if not defined SRC if exist "%SCRIPT_DIR%clipai_win.py" set "SRC=%SCRIPT_DIR%clipai_win.py"
if not defined SRC (
  echo [失败] 没找到 clipai_win.py：请把本脚本放在 ClipAI 项目文件夹里运行
  goto :fail
)
set "INSTALL_DIR=%LOCALAPPDATA%\ClipAI"
if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"
copy /y "%SRC%" "%INSTALL_DIR%\clipai_win.py" >nul
rem 写配置：用 clipai 自己的命令合并已有设置
if not defined CLOUD %PY% "%INSTALL_DIR%\clipai_win.py" model %MODEL% >nul
if not defined CLOUD %PY% "%INSTALL_DIR%\clipai_win.py" ollama http://127.0.0.1:11434 >nul
%PY% "%INSTALL_DIR%\clipai_win.py" auto on >nul
%PY% "%INSTALL_DIR%\clipai_win.py" summary on >nul
if defined CLOUD (echo 配置已写：云端模式，待选服务商) else (echo 配置已写：模型 %MODEL%，地址 http://127.0.0.1:11434)
%PY% "%INSTALL_DIR%\clipai_win.py" autostart on
rem 已在运行则不重复启动
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*clipai_win.py*' -and ($_.CommandLine -like '*tray*' -or $_.CommandLine -like '*daemon*') }) { exit 0 } else { exit 1 }"
if errorlevel 1 (
  where pythonw >nul 2>nul
  if not errorlevel 1 (
    start "" pythonw "%INSTALL_DIR%\clipai_win.py" tray
  ) else (
    where pyw >nul 2>nul
    if not errorlevel 1 (start "" pyw -3 "%INSTALL_DIR%\clipai_win.py" tray) else (start "" /min %PY% "%INSTALL_DIR%\clipai_win.py" tray)
  )
  echo [完成] ClipAI 监听已启动（托盘图标），并设为开机自启
) else (
  echo [完成] ClipAI 监听已在运行，自启已确认
)
%PY% "%INSTALL_DIR%\clipai_win.py" --json status

if defined CLOUD goto :cloud_done
rem ---------- 7. 实测翻译 ----------
echo.
echo ==^> 第6步：实测翻译（首次要加载模型，可能等十几秒）
%PY% "%INSTALL_DIR%\clipai_win.py" test "The new library opens next Monday and students can borrow books with their campus cards."
if errorlevel 1 (
  echo [提示] 实测没通过：确认 Ollama 在运行、模型已下载，再复制一句英文试
) else (
  echo [完成] 实测通过：复制英文，粘贴就是中文
)

echo.
echo === ClipAI 装好了！===
echo 用法：任意地方复制一句英文，等1-2秒，粘贴就是中文；复制长文自动总结。
echo 前缀：译: 总结: 润色: 解释: 答:
echo 模型：%MODEL%（本机 Ollama，内容不外传）
goto :end

:cloud_done
echo.
echo === ClipAI 本体装好了（云端模式）===
echo 下一步：运行 daycopy cloud，选云端服务商、填密钥、验证通过即切换。
echo 之后用法：任意地方复制一句英文，等1-2秒，粘贴就是中文。
goto :end

:api_up
curl -s --noproxy "*" --max-time 3 %OLLAMA_API%/api/version >nul 2>nul
exit /b %errorlevel%

:wait_api
for /l %%i in (1,1,15) do (
  call :api_up
  if not errorlevel 1 exit /b 0
  timeout /t 2 /nobreak >nul
)
exit /b 1

:fail
echo.
echo 安装未完成，按上面提示处理后重新双击本脚本即可（已装部分不会重装）。
if not defined NOPAUSE pause
exit /b 1

:end
if not defined NOPAUSE pause
exit /b 0
