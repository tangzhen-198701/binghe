@echo off
setlocal
chcp 65001 >nul
set "chrome=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%chrome%" set "chrome=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%chrome%" set "chrome=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if not exist "%chrome%" (
    echo 找不到 Google Chrome，请检查安装位置。
    pause
    exit /b 1
)
if not defined LOCALAPPDATA exit /b 1
set "base=%LOCALAPPDATA%\IceAgeAutoCompanion\DualLoginTest"
set "game=https://www.wanyiwan.top/game/sgbhsd"
if /i "%~1"=="--check" (
    echo "%chrome%"
    echo A "%base%\A"
    echo B "%base%\B"
    exit /b 0
)
echo 请用支付宝账号 A 扫码进入主城，记下区服和角色后回到这里。
start "" "%chrome%" --user-data-dir="%base%\A" --no-first-run --no-default-browser-check --window-size=850,850 --window-position=0,0 "%game%"
echo 按任意键打开账号 B 的独立窗口。取消请直接关闭本命令窗口。
pause >nul
start "" "%chrome%" --user-data-dir="%base%\B" --no-first-run --no-default-browser-check --window-size=850,850 --window-position=650,0 "%game%"
