@echo off
setlocal
echo Building Z8_SERVER_MINI.exe...
"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /target:winexe /platform:anycpu /optimize+ /out:"%~dp0Z8_SERVER_MINI.exe" /r:System.dll,System.Windows.Forms.dll,System.Drawing.dll,System.Web.Extensions.dll "%~dp0src_mini\Z8ServerMini.cs"
if %ERRORLEVEL% equ 0 (
    echo [OK] Build success: %~dp0Z8_SERVER_MINI.exe
) else (
    echo [ERROR] Build failed!
)
pause
