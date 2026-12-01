@echo off
setlocal
echo Building TOOL_DIEU_HANH_BOT_Z8.exe...
"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /target:winexe /platform:anycpu /optimize+ /out:"%~dp0TOOL_DIEU_HANH_BOT_Z8.exe" /r:System.dll,System.Windows.Forms.dll,System.Drawing.dll,System.Web.Extensions.dll,Microsoft.VisualBasic.dll "%~dp0src_csharp\*.cs"
if %ERRORLEVEL% equ 0 (
    echo [OK] Build success: %~dp0TOOL_DIEU_HANH_BOT_Z8.exe
) else (
    echo [ERROR] Build failed!
)
pause
