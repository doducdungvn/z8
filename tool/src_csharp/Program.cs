using System;
using System.Threading;
using System.Windows.Forms;
using System.Runtime.InteropServices;

namespace Z8BotController
{
    static class Program
    {
        private const string AppMutexName = "Global\\Z8_Bot_Controller_Native_CSharp_Mutex";

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern IntPtr FindWindow(string lpClassName, string lpWindowName);

        private const int SW_RESTORE = 9;

        [STAThread]
        static void Main()
        {
            bool createdNew;
            using (var mutex = new Mutex(true, AppMutexName, out createdNew))
            {
                if (!createdNew)
                {
                    // Đã có instance đang chạy -> Kích hoạt cửa sổ cũ lên trên cùng
                    IntPtr hwnd = FindWindow(null, "☆ Z8™ - BẢNG ĐIỀU HÀNH & QUẢN TRỊ TELEGRAM BOT ☆");
                    if (hwnd != IntPtr.Zero)
                    {
                        ShowWindow(hwnd, SW_RESTORE);
                        SetForegroundWindow(hwnd);
                    }
                    return;
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);

                Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
                Application.ThreadException += (s, e) => { };
                AppDomain.CurrentDomain.UnhandledException += (s, e) => { };

                Application.Run(new MainForm());
            }
        }
    }
}
