@echo off
chcp 65001 >nul
echo ============================================================
echo   BIÊN DỊCH TOOL ĐIỀU HÀNH BOT TELEGRAM Z8 (C# WINFORMS NATIVE)
echo ============================================================

set CSC=C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe

if not exist "%CSC%" (
    set CSC=C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe
)

if not exist "%CSC%" (
    echo [LỖI] Không tìm thấy trình biên dịch csc.exe!
    pause
    exit /b 1
)

echo Đang biên dịch...
"%CSC%" /target:winexe /optimize+ /platform:anycpu /win32icon:"%~dp0app.ico" /out:"%~dp0..\..\TOOL_DIEU_HANH_BOT_Z8.exe" /r:System.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll /r:Microsoft.VisualBasic.dll "%~dp0Program.cs" "%~dp0MainForm.cs" "%~dp0ApiClient.cs"

if %ERRORLEVEL% equ 0 (
    echo [THÀNH CÔNG] Đã tạo file: TOOL_DIEU_HANH_BOT_Z8.exe
    copy /y "%~dp0..\..\TOOL_DIEU_HANH_BOT_Z8.exe" "%~dp0..\TOOL_DIEU_HANH_BOT_Z8.exe" >nul
) else (
    echo [THẤT BẠI] Quá trình biên dịch xảy ra lỗi!
)

pause
