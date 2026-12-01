using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

namespace Z8ServerMini
{
    static class Program
    {
        private static Mutex _singleInstanceMutex;

        [STAThread]
        static void Main()
        {
            bool createdNew;
            _singleInstanceMutex = new Mutex(true, "Global\\Z8_SERVER_MINI_SINGLE_INSTANCE", out createdNew);
            if (!createdNew)
            {
                MessageBox.Show("Z8 Server Mini đang chạy sẵn (kiểm tra khay đồng hồ góc phải màn hình).",
                    "Z8 Server Mini", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }

            try
            {
                ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | SecurityProtocolType.Tls12 | SecurityProtocolType.Tls;
                ServicePointManager.ServerCertificateValidationCallback = delegate { return true; };
            }
            catch { }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new MiniServerForm());
            GC.KeepAlive(_singleInstanceMutex);
        }
    }

    public class MiniServerForm : Form
    {
        private const string CLOUD_URL = "https://z8-jv1z.onrender.com";
        private const string LOCAL_URL = "http://127.0.0.1:5005";

        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer() { MaxJsonLength = int.MaxValue };

        // Header
        private Label lblStatus;

        // Server selection
        private TextBox txtServerUrl;
        private Button btnConnect;
        private Button btnPickCloud;
        private Button btnPickLocal;
        private Button btnPickLan;

        // Token config
        private TextBox txtBotToken;
        private Button btnToggleToken;
        private Button btnTestToken;
        private Button btnSaveToken;

        // Controls
        private Button btnToggleServer;
        private Button btnRestartServer;
        private Button btnOpenWeb;
        private CheckBox chkAutoStart;
        private CheckBox chkPreventSleep;
        private Label lblNote;

        private NotifyIcon trayIcon;
        private ContextMenuStrip trayMenu;
        private System.Windows.Forms.Timer pollTimer;

        private string currentUrl = LOCAL_URL;
        private string lanUrl = LOCAL_URL;
        private string authToken = "";
        private string adminPassword = "123456";

        private bool isLocalPortAlive = false;
        private bool isServerOnline = false;
        private bool isBotRunning = false;
        private bool isBusy = false;
        private bool isExiting = false;

        [DllImport("kernel32.dll", CharSet = CharSet.Auto, SetLastError = true)]
        private static extern uint SetThreadExecutionState(uint esFlags);
        private const uint ES_CONTINUOUS = 0x80000000;
        private const uint ES_SYSTEM_REQUIRED = 0x00000001;
        private const uint ES_DISPLAY_REQUIRED = 0x00000002;

        public MiniServerForm()
        {
            lanUrl = "http://" + GetLocalIP() + ":5005";
            InitializeUI();
            SetupTray();
            LoadAutoStartState();

            pollTimer = new System.Windows.Forms.Timer();
            pollTimer.Interval = 3000;
            pollTimer.Tick += delegate { PollStatusAsync(); };
            pollTimer.Start();

            this.Shown += delegate
            {
                ConnectAndLoadConfigAsync();
            };
        }

        private bool IsLocalTarget()
        {
            string u = (currentUrl ?? "").Trim().ToLower();
            return u.Contains("127.0.0.1") || u.Contains("localhost") || u == lanUrl.ToLower();
        }

        private void InitializeUI()
        {
            this.Text = "Z8 Server Mini - Bật/Tắt Server & Token";
            this.Size = new Size(510, 415);
            this.FormBorderStyle = FormBorderStyle.FixedSingle;
            this.MaximizeBox = false;
            this.StartPosition = FormStartPosition.CenterScreen;
            this.BackColor = Color.FromArgb(15, 23, 42);
            this.ForeColor = Color.White;
            this.Font = new Font("Segoe UI", 9.25f);

            try { this.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            // Header bar
            Panel pnlHeader = new Panel
            {
                Dock = DockStyle.Top,
                Height = 50,
                BackColor = Color.FromArgb(30, 41, 59)
            };

            Label lblTitle = new Label
            {
                Text = "⚡ Z8 SERVER MINI",
                Font = new Font("Segoe UI", 11f, FontStyle.Bold),
                ForeColor = Color.FromArgb(56, 189, 248),
                Location = new Point(14, 14),
                AutoSize = true
            };

            lblStatus = new Label
            {
                Text = "● ĐANG KIỂM TRA...",
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(250, 204, 21),
                Location = new Point(220, 15),
                Size = new Size(260, 22),
                TextAlign = ContentAlignment.MiddleRight
            };

            pnlHeader.Controls.Add(lblTitle);
            pnlHeader.Controls.Add(lblStatus);
            this.Controls.Add(pnlHeader);

            // Section 1: Chọn Server Backend
            Label lServer = new Label
            {
                Text = "🌐 Địa chỉ Máy Chủ Backend:",
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(226, 232, 240),
                Location = new Point(14, 62),
                AutoSize = true
            };

            txtServerUrl = new TextBox
            {
                Text = currentUrl,
                Location = new Point(14, 84),
                Size = new Size(374, 26),
                Font = new Font("Consolas", 9.5f),
                BackColor = Color.FromArgb(30, 41, 59),
                ForeColor = Color.White,
                BorderStyle = BorderStyle.FixedSingle
            };

            btnConnect = new Button
            {
                Text = "🔗 Kết nối",
                Location = new Point(394, 83),
                Size = new Size(88, 27),
                BackColor = Color.FromArgb(51, 65, 85),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnConnect.FlatAppearance.BorderSize = 0;
            btnConnect.Click += delegate
            {
                currentUrl = txtServerUrl.Text.Trim().TrimEnd('/');
                HighlightServerButtons();
                ConnectAndLoadConfigAsync();
            };

            btnPickCloud = new Button
            {
                Text = "☁ Render Cloud",
                Location = new Point(14, 117),
                Size = new Size(138, 28),
                BackColor = Color.FromArgb(30, 41, 59),
                ForeColor = Color.FromArgb(203, 213, 225),
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnPickCloud.FlatAppearance.BorderColor = Color.FromArgb(71, 85, 105);
            btnPickCloud.Click += delegate { SelectServerUrl(CLOUD_URL); };

            btnPickLocal = new Button
            {
                Text = "💻 Cục bộ (5005)",
                Location = new Point(160, 117),
                Size = new Size(146, 28),
                BackColor = Color.FromArgb(2, 132, 199),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnPickLocal.FlatAppearance.BorderColor = Color.FromArgb(56, 189, 248);
            btnPickLocal.Click += delegate { SelectServerUrl(LOCAL_URL); };

            btnPickLan = new Button
            {
                Text = "🌐 Mạng LAN",
                Location = new Point(314, 117),
                Size = new Size(168, 28),
                BackColor = Color.FromArgb(30, 41, 59),
                ForeColor = Color.FromArgb(203, 213, 225),
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnPickLan.FlatAppearance.BorderColor = Color.FromArgb(71, 85, 105);
            btnPickLan.Click += delegate
            {
                lanUrl = "http://" + GetLocalIP() + ":5005";
                SelectServerUrl(lanUrl);
            };

            this.Controls.AddRange(new Control[] {
                lServer, txtServerUrl, btnConnect, btnPickCloud, btnPickLocal, btnPickLan
            });

            // Section 2: Telegram Bot Token
            Label lToken = new Label
            {
                Text = "🔑 Telegram Bot Token:",
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(226, 232, 240),
                Location = new Point(14, 158),
                AutoSize = true
            };

            txtBotToken = new TextBox
            {
                Location = new Point(14, 180),
                Size = new Size(286, 26),
                Font = new Font("Consolas", 9.5f),
                BackColor = Color.FromArgb(30, 41, 59),
                ForeColor = Color.White,
                BorderStyle = BorderStyle.FixedSingle,
                UseSystemPasswordChar = true
            };

            btnToggleToken = new Button
            {
                Text = "👁",
                Location = new Point(304, 179),
                Size = new Size(34, 27),
                BackColor = Color.FromArgb(51, 65, 85),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f),
                Cursor = Cursors.Hand
            };
            btnToggleToken.FlatAppearance.BorderSize = 0;
            btnToggleToken.Click += delegate { txtBotToken.UseSystemPasswordChar = !txtBotToken.UseSystemPasswordChar; };

            btnTestToken = new Button
            {
                Text = "⚡ Test",
                Location = new Point(342, 179),
                Size = new Size(64, 27),
                BackColor = Color.FromArgb(2, 132, 199),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnTestToken.FlatAppearance.BorderSize = 0;
            btnTestToken.Click += delegate { TestTokenAsync(); };

            btnSaveToken = new Button
            {
                Text = "💾 Lưu",
                Location = new Point(410, 179),
                Size = new Size(72, 27),
                BackColor = Color.FromArgb(5, 150, 105),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnSaveToken.FlatAppearance.BorderSize = 0;
            btnSaveToken.Click += delegate { SaveTokenAsync(); };

            this.Controls.AddRange(new Control[] {
                lToken, txtBotToken, btnToggleToken, btnTestToken, btnSaveToken
            });

            // Divider
            Panel divider = new Panel
            {
                Location = new Point(14, 222),
                Size = new Size(468, 1),
                BackColor = Color.FromArgb(51, 65, 85)
            };
            this.Controls.Add(divider);

            // Section 3: Main Action Buttons
            btnToggleServer = new Button
            {
                Text = "▶ BẬT SERVER",
                Location = new Point(14, 236),
                Size = new Size(216, 46),
                BackColor = Color.FromArgb(22, 163, 74),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 10.5f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnToggleServer.FlatAppearance.BorderSize = 0;
            btnToggleServer.Click += delegate { ToggleServerOrBot(); };

            btnRestartServer = new Button
            {
                Text = "🔄 Khởi động lại",
                Location = new Point(238, 236),
                Size = new Size(124, 46),
                BackColor = Color.FromArgb(2, 132, 199),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnRestartServer.FlatAppearance.BorderSize = 0;
            btnRestartServer.Click += delegate { RestartLocalServer(); };

            btnOpenWeb = new Button
            {
                Text = "🌐 Mở Web",
                Location = new Point(370, 236),
                Size = new Size(112, 46),
                BackColor = Color.FromArgb(71, 85, 105),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            btnOpenWeb.FlatAppearance.BorderSize = 0;
            btnOpenWeb.Click += delegate { OpenWebAdmin(); };

            this.Controls.AddRange(new Control[] { btnToggleServer, btnRestartServer, btnOpenWeb });

            // Bottom options
            chkAutoStart = new CheckBox
            {
                Text = "Chạy cùng Windows",
                Location = new Point(16, 298),
                AutoSize = true,
                ForeColor = Color.FromArgb(203, 213, 225),
                Font = new Font("Segoe UI", 8.5f),
                Cursor = Cursors.Hand
            };
            chkAutoStart.CheckedChanged += delegate { ToggleAutoStart(chkAutoStart.Checked); };

            chkPreventSleep = new CheckBox
            {
                Text = "Chống máy tính Sleep",
                Checked = true,
                Location = new Point(210, 298),
                AutoSize = true,
                ForeColor = Color.FromArgb(203, 213, 225),
                Font = new Font("Segoe UI", 8.5f),
                Cursor = Cursors.Hand
            };
            chkPreventSleep.CheckedChanged += delegate { ApplySleepMode(); };
            ApplySleepMode();

            lblNote = new Label
            {
                Text = "Đóng cửa sổ [X] sẽ thu nhỏ xuống khay đồng hồ. IP LAN: " + lanUrl,
                Location = new Point(14, 332),
                Size = new Size(468, 36),
                ForeColor = Color.FromArgb(148, 163, 184),
                Font = new Font("Segoe UI", 8.25f)
            };

            this.Controls.AddRange(new Control[] { chkAutoStart, chkPreventSleep, lblNote });
            this.FormClosing += MiniServerForm_FormClosing;
            HighlightServerButtons();
        }

        private void SelectServerUrl(string url)
        {
            currentUrl = url.Trim().TrimEnd('/');
            txtServerUrl.Text = currentUrl;
            authToken = "";
            HighlightServerButtons();
            ConnectAndLoadConfigAsync();
        }

        private void HighlightServerButtons()
        {
            string u = (currentUrl ?? "").ToLower();
            bool isCloud = u.Contains("onrender.com") || u.StartsWith("https://");
            bool isLocal = u.Contains("127.0.0.1") || u.Contains("localhost");
            bool isLan = !isCloud && !isLocal;

            StylePickBtn(btnPickCloud, isCloud);
            StylePickBtn(btnPickLocal, isLocal);
            StylePickBtn(btnPickLan, isLan);
            btnRestartServer.Enabled = IsLocalTarget();
            UpdateButtonsUI();
        }

        private void StylePickBtn(Button btn, bool active)
        {
            if (active)
            {
                btn.BackColor = Color.FromArgb(2, 132, 199);
                btn.ForeColor = Color.White;
                btn.FlatAppearance.BorderColor = Color.FromArgb(56, 189, 248);
            }
            else
            {
                btn.BackColor = Color.FromArgb(30, 41, 59);
                btn.ForeColor = Color.FromArgb(203, 213, 225);
                btn.FlatAppearance.BorderColor = Color.FromArgb(71, 85, 105);
            }
        }

        private void SetupTray()
        {
            trayMenu = new ContextMenuStrip();
            trayMenu.Items.Add("Mở Z8 Server Mini", null, delegate { ShowFromTray(); });
            trayMenu.Items.Add("▶ Bật Server Local", null, delegate { if (!isLocalPortAlive) StartLocalServerAsync(); });
            trayMenu.Items.Add("■ Tắt Server Local", null, delegate { if (isLocalPortAlive) StopLocalServerAsync(); });
            trayMenu.Items.Add("-");
            trayMenu.Items.Add("Thoát hẳn", null, delegate { ExitApp(); });

            Icon ico = SystemIcons.Application;
            try { ico = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            trayIcon = new NotifyIcon
            {
                Text = "Z8 Server Mini",
                Icon = ico,
                ContextMenuStrip = trayMenu,
                Visible = true
            };
            trayIcon.DoubleClick += delegate { ShowFromTray(); };
        }

        private void ShowFromTray()
        {
            this.Show();
            this.WindowState = FormWindowState.Normal;
            this.BringToFront();
            this.Activate();
        }

        private void ExitApp()
        {
            isExiting = true;
            try { SetThreadExecutionState(ES_CONTINUOUS); } catch { }
            if (trayIcon != null) trayIcon.Visible = false;
            Application.Exit();
        }

        private void MiniServerForm_FormClosing(object sender, FormClosingEventArgs e)
        {
            if (!isExiting)
            {
                e.Cancel = true;
                this.Hide();
                trayIcon.ShowBalloonTip(1500, "Z8 Server Mini", "Đã thu nhỏ xuống khay đồng hồ. Nháy đúp icon để mở lại.", ToolTipIcon.Info);
            }
        }

        private void ApplySleepMode()
        {
            try
            {
                if (chkPreventSleep != null && chkPreventSleep.Checked)
                    SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED);
                else
                    SetThreadExecutionState(ES_CONTINUOUS);
            }
            catch { }
        }

        private void SafeUI(Action act)
        {
            if (this.IsDisposed || !this.IsHandleCreated) return;
            try
            {
                if (this.InvokeRequired) this.BeginInvoke(act);
                else act();
            }
            catch { }
        }

        private string GetLocalIP()
        {
            try
            {
                using (Socket s = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, 0))
                {
                    s.Connect("8.8.8.8", 65530);
                    IPEndPoint ep = s.LocalEndPoint as IPEndPoint;
                    if (ep != null) return ep.Address.ToString();
                }
            }
            catch { }
            return "127.0.0.1";
        }

        private bool IsPort5005Alive()
        {
            try
            {
                using (TcpClient tcp = new TcpClient())
                {
                    IAsyncResult ar = tcp.BeginConnect("127.0.0.1", 5005, null, null);
                    bool ok = ar.AsyncWaitHandle.WaitOne(400, false);
                    if (ok && tcp.Connected)
                    {
                        tcp.EndConnect(ar);
                        return true;
                    }
                }
            }
            catch { }
            return false;
        }

        // ================= HTTP API HELPERS =================
        private Dictionary<string, object> ApiRequest(string method, string endpoint, object body, int timeoutMs)
        {
            try
            {
                string url = currentUrl.TrimEnd('/') + endpoint;
                var req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = method;
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
                req.Accept = "application/json";
                req.UserAgent = "Z8ServerMini/1.0";
                if (!string.IsNullOrEmpty(authToken))
                    req.Headers["Authorization"] = "Bearer " + authToken;
                if (!string.IsNullOrEmpty(adminPassword))
                    req.Headers["X-Admin-Password"] = adminPassword;

                if (body != null && method != "GET")
                {
                    req.ContentType = "application/json; charset=utf-8";
                    byte[] bytes = Encoding.UTF8.GetBytes(Json.Serialize(body));
                    req.ContentLength = bytes.Length;
                    using (var st = req.GetRequestStream()) st.Write(bytes, 0, bytes.Length);
                }

                using (var resp = (HttpWebResponse)req.GetResponse())
                using (var sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                {
                    return Json.Deserialize<Dictionary<string, object>>(sr.ReadToEnd());
                }
            }
            catch (WebException wex)
            {
                if (wex.Response != null)
                {
                    try
                    {
                        using (var sr = new StreamReader(wex.Response.GetResponseStream(), Encoding.UTF8))
                        {
                            var d = Json.Deserialize<Dictionary<string, object>>(sr.ReadToEnd());
                            if (d != null) return d;
                        }
                    }
                    catch { }
                }
                return new Dictionary<string, object> { { "success", false }, { "error", wex.Message } };
            }
            catch (Exception ex)
            {
                return new Dictionary<string, object> { { "success", false }, { "error", ex.Message } };
            }
        }

        private void EnsureAuth()
        {
            var res = ApiRequest("POST", "/api/bot/login", new Dictionary<string, object> { { "password", adminPassword } }, 5000);
            if (res != null && res.ContainsKey("token") && res["token"] != null)
            {
                authToken = Convert.ToString(res["token"]);
            }
        }

        private void ConnectAndLoadConfigAsync()
        {
            SetNote("⏳ Đang kết nối tới " + currentUrl + " ...", Color.FromArgb(250, 204, 21));
            ThreadPool.QueueUserWorkItem(delegate
            {
                bool localAlive = IsPort5005Alive();
                var st = ApiRequest("GET", "/api/bot/status", null, 6000);
                bool online = st != null && (st.ContainsKey("running") || st.ContainsKey("is_running"));
                bool botRun = online && st.ContainsKey("running") && Convert.ToBoolean(st["running"]);

                string loadedToken = null;
                if (online)
                {
                    EnsureAuth();
                    var cfg = ApiRequest("GET", "/api/bot/config", null, 6000);
                    if (cfg != null && cfg.ContainsKey("bot_token") && cfg["bot_token"] != null)
                    {
                        loadedToken = Convert.ToString(cfg["bot_token"]);
                    }
                }

                SafeUI(delegate
                {
                    isLocalPortAlive = localAlive;
                    isServerOnline = online;
                    isBotRunning = botRun;
                    if (loadedToken != null) txtBotToken.Text = loadedToken;
                    UpdateButtonsUI();
                    if (online)
                        SetNote("✓ Đã kết nối " + currentUrl + (botRun ? " (Bot ĐANG BẬT)" : " (Bot đang dừng)"), Color.FromArgb(74, 222, 128));
                    else
                        SetNote("⚠ Không kết nối được " + currentUrl + (IsLocalTarget() ? " — Bấm [▶ BẬT SERVER] để khởi động." : ""), Color.FromArgb(250, 204, 21));
                });
            });
        }

        private void PollStatusAsync()
        {
            if (isBusy) return;
            ThreadPool.QueueUserWorkItem(delegate
            {
                bool localAlive = IsPort5005Alive();
                var st = ApiRequest("GET", "/api/bot/status", null, 3500);
                bool online = st != null && (st.ContainsKey("running") || st.ContainsKey("is_running"));
                bool botRun = online && st.ContainsKey("running") && Convert.ToBoolean(st["running"]);

                SafeUI(delegate
                {
                    if (isBusy) return;
                    isLocalPortAlive = localAlive;
                    isServerOnline = online;
                    isBotRunning = botRun;
                    UpdateButtonsUI();
                });
            });
        }

        private void UpdateButtonsUI()
        {
            if (IsLocalTarget())
            {
                if (isLocalPortAlive)
                {
                    lblStatus.Text = isBotRunning ? "🟢 SERVER CHẠY • BOT BẬT" : "🟡 SERVER CHẠY • BOT DỪNG";
                    lblStatus.ForeColor = Color.FromArgb(74, 222, 128);
                    btnToggleServer.Text = "■ TẮT SERVER";
                    btnToggleServer.BackColor = Color.FromArgb(220, 38, 38);
                }
                else
                {
                    lblStatus.Text = "🔴 SERVER ĐÃ TẮT";
                    lblStatus.ForeColor = Color.FromArgb(248, 113, 113);
                    btnToggleServer.Text = "▶ BẬT SERVER";
                    btnToggleServer.BackColor = Color.FromArgb(22, 163, 74);
                }
            }
            else
            {
                // Cloud / Remote server
                if (isServerOnline)
                {
                    lblStatus.Text = isBotRunning ? "☁ CLOUD ONLINE • BOT BẬT" : "☁ CLOUD ONLINE • BOT DỪNG";
                    lblStatus.ForeColor = isBotRunning ? Color.FromArgb(74, 222, 128) : Color.FromArgb(250, 204, 21);
                    btnToggleServer.Text = isBotRunning ? "■ TẮT BOT (CLOUD)" : "▶ BẬT BOT (CLOUD)";
                    btnToggleServer.BackColor = isBotRunning ? Color.FromArgb(220, 38, 38) : Color.FromArgb(22, 163, 74);
                }
                else
                {
                    lblStatus.Text = "🔴 MẤT KẾT NỐI CLOUD";
                    lblStatus.ForeColor = Color.FromArgb(248, 113, 113);
                    btnToggleServer.Text = "🔄 KẾT NỐI LẠI";
                    btnToggleServer.BackColor = Color.FromArgb(2, 132, 199);
                }
            }
            if (trayIcon != null) trayIcon.Text = "Z8 Server Mini - " + lblStatus.Text;
        }

        // ================= TOKEN TEST & SAVE =================
        private void TestTokenAsync()
        {
            string tk = txtBotToken.Text.Trim();
            if (string.IsNullOrEmpty(tk))
            {
                SetNote("⚠ Vui lòng nhập Telegram Bot Token trước khi Test!", Color.FromArgb(250, 204, 21));
                return;
            }
            SetNote("⏳ Đang kiểm tra Token với Telegram...", Color.FromArgb(250, 204, 21));
            ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    var req = (HttpWebRequest)WebRequest.Create("https://api.telegram.org/bot" + tk + "/getMe");
                    req.Timeout = 7000;
                    using (var resp = (HttpWebResponse)req.GetResponse())
                    using (var sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    {
                        var data = Json.Deserialize<Dictionary<string, object>>(sr.ReadToEnd());
                        if (data != null && data.ContainsKey("ok") && Convert.ToBoolean(data["ok"]))
                        {
                            var info = data["result"] as Dictionary<string, object>;
                            string uname = info != null && info.ContainsKey("username") ? "@" + info["username"] : "Bot";
                            SafeUI(delegate { SetNote("✓ Token hợp lệ! Bot: " + uname, Color.FromArgb(74, 222, 128)); });
                            return;
                        }
                    }
                    SafeUI(delegate { SetNote("✕ Token không hợp lệ!", Color.FromArgb(248, 113, 113)); });
                }
                catch (Exception ex)
                {
                    SafeUI(delegate { SetNote("✕ Lỗi kiểm tra Token: " + ex.Message, Color.FromArgb(248, 113, 113)); });
                }
            });
        }

        private void SaveTokenAsync()
        {
            string tk = txtBotToken.Text.Trim();
            if (string.IsNullOrEmpty(tk))
            {
                SetNote("⚠ Vui lòng nhập Token trước khi Lưu!", Color.FromArgb(250, 204, 21));
                return;
            }
            SetNote("⏳ Đang lưu Token lên " + currentUrl + " ...", Color.FromArgb(250, 204, 21));
            ThreadPool.QueueUserWorkItem(delegate
            {
                EnsureAuth();
                var res = ApiRequest("POST", "/api/bot/config", new Dictionary<string, object> { { "bot_token", tk } }, 10000);
                bool ok = res != null && res.ContainsKey("success") && Convert.ToBoolean(res["success"]);
                string err = res != null && res.ContainsKey("error") ? Convert.ToString(res["error"]) : "Không lưu được (kiểm tra kết nối hoặc mật khẩu admin)";
                SafeUI(delegate
                {
                    if (ok) SetNote("✓ Đã lưu Bot Token lên server thành công!", Color.FromArgb(74, 222, 128));
                    else SetNote("✕ Lỗi lưu Token: " + err, Color.FromArgb(248, 113, 113));
                });
            });
        }

        // ================= START / STOP / RESTART =================
        private void ToggleServerOrBot()
        {
            if (isBusy) return;
            if (IsLocalTarget())
            {
                if (isLocalPortAlive) StopLocalServerAsync();
                else StartLocalServerAsync();
            }
            else
            {
                if (!isServerOnline)
                {
                    ConnectAndLoadConfigAsync();
                    return;
                }
                isBusy = true;
                bool wantStop = isBotRunning;
                SetNote(wantStop ? "⏳ Đang tắt Bot trên Cloud..." : "⏳ Đang bật Bot trên Cloud...", Color.FromArgb(250, 204, 21));
                ThreadPool.QueueUserWorkItem(delegate
                {
                    EnsureAuth();
                    var res = ApiRequest("POST", wantStop ? "/api/bot/stop" : "/api/bot/start", new Dictionary<string, object>(), 12000);
                    SafeUI(delegate
                    {
                        isBusy = false;
                        PollStatusAsync();
                        SetNote(wantStop ? "✓ Đã gửi lệnh Tắt Bot trên Cloud." : "✓ Đã gửi lệnh Bật Bot trên Cloud.", Color.FromArgb(74, 222, 128));
                    });
                });
            }
        }

        private void RestartLocalServer()
        {
            if (isBusy || !IsLocalTarget()) return;
            isBusy = true;
            SetNote("⏳ Đang khởi động lại Server Cục bộ...", Color.FromArgb(250, 204, 21));
            ThreadPool.QueueUserWorkItem(delegate
            {
                KillPort5005Processes();
                Thread.Sleep(700);
                string err;
                bool ok = LaunchBackend(out err);
                SafeUI(delegate
                {
                    isBusy = false;
                    isLocalPortAlive = ok;
                    isServerOnline = ok;
                    UpdateButtonsUI();
                    if (ok) ConnectAndLoadConfigAsync();
                    else SetNote("✕ Lỗi khởi động lại: " + err, Color.FromArgb(248, 113, 113));
                });
            });
        }

        private void StartLocalServerAsync()
        {
            isBusy = true;
            btnToggleServer.Enabled = false;
            SetNote("⏳ Đang bật Backend Server ngầm trên cổng 5005...", Color.FromArgb(250, 204, 21));
            ThreadPool.QueueUserWorkItem(delegate
            {
                string err;
                bool ok = LaunchBackend(out err);
                SafeUI(delegate
                {
                    isBusy = false;
                    btnToggleServer.Enabled = true;
                    isLocalPortAlive = ok;
                    isServerOnline = ok;
                    UpdateButtonsUI();
                    if (ok) ConnectAndLoadConfigAsync();
                    else SetNote("✕ Không bật được Server: " + err, Color.FromArgb(248, 113, 113));
                });
            });
        }

        private void StopLocalServerAsync()
        {
            isBusy = true;
            btnToggleServer.Enabled = false;
            SetNote("⏳ Đang tắt Backend Server...", Color.FromArgb(250, 204, 21));
            ThreadPool.QueueUserWorkItem(delegate
            {
                KillPort5005Processes();
                Thread.Sleep(500);
                bool stillAlive = IsPort5005Alive();
                SafeUI(delegate
                {
                    isBusy = false;
                    btnToggleServer.Enabled = true;
                    isLocalPortAlive = stillAlive;
                    isServerOnline = stillAlive;
                    isBotRunning = false;
                    UpdateButtonsUI();
                    if (!stillAlive) SetNote("✓ Đã TẮT Server hoàn toàn.", Color.FromArgb(248, 113, 113));
                    else SetNote("⚠ Cổng 5005 vẫn đang mở.", Color.FromArgb(250, 204, 21));
                });
            });
        }

        private string ResolveLkDir()
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string dir = baseDir.TrimEnd('\\', '/');
            if (Path.GetFileName(dir).Equals("tool", StringComparison.OrdinalIgnoreCase))
                dir = Path.GetFullPath(Path.Combine(dir, ".."));
            if (File.Exists(Path.Combine(dir, @"telegram_bot\app.py")))
                return dir;
            return @"C:\inetpub\wwwroot\lk";
        }

        private string FindPythonExe()
        {
            string userProf = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string[] candidates = new string[]
            {
                Path.Combine(userProf, @"AppData\Local\Programs\Python\Python313\python.exe"),
                Path.Combine(userProf, @"AppData\Local\Programs\Python\Python312\python.exe"),
                Path.Combine(userProf, @"AppData\Local\Programs\Python\Python311\python.exe"),
                @"C:\Python313\python.exe",
                @"C:\Python312\python.exe",
                "python.exe"
            };
            foreach (string c in candidates)
            {
                if (File.Exists(c)) return c;
            }
            return "python.exe";
        }

        private bool LaunchBackend(out string error)
        {
            error = "";
            if (IsPort5005Alive()) return true;
            try
            {
                string lkDir = ResolveLkDir();
                string botDir = Path.Combine(lkDir, "telegram_bot");
                string appPy = Path.Combine(botDir, "app.py");
                if (!File.Exists(appPy))
                {
                    error = "Không tìm thấy " + appPy;
                    return false;
                }

                ProcessStartInfo psi = new ProcessStartInfo
                {
                    FileName = FindPythonExe(),
                    Arguments = "\"" + appPy + "\"",
                    WorkingDirectory = botDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden
                };
                Process.Start(psi);

                for (int i = 0; i < 16; i++)
                {
                    Thread.Sleep(500);
                    if (IsPort5005Alive()) return true;
                }
                error = "Quá thời gian chờ cổng 5005 khởi động.";
                return false;
            }
            catch (Exception ex)
            {
                error = ex.Message;
                return false;
            }
        }

        private void KillPort5005Processes()
        {
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo
                {
                    FileName = "cmd.exe",
                    Arguments = "/c netstat -ano | findstr :5005 | findstr LISTENING",
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                    CreateNoWindow = true
                };
                using (Process p = Process.Start(psi))
                {
                    string output = p.StandardOutput.ReadToEnd();
                    p.WaitForExit(3000);
                    string[] lines = output.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
                    foreach (string line in lines)
                    {
                        string[] parts = line.Trim().Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                        if (parts.Length >= 5)
                        {
                            int pid;
                            if (int.TryParse(parts[parts.Length - 1], out pid) && pid > 4)
                            {
                                try
                                {
                                    Process proc = Process.GetProcessById(pid);
                                    proc.Kill();
                                    proc.WaitForExit(2000);
                                }
                                catch { }
                            }
                        }
                    }
                }
            }
            catch { }
        }

        private void OpenWebAdmin()
        {
            try
            {
                string lkDir = ResolveLkDir();
                string htmlPath = Path.Combine(lkDir, "index.html");
                if (File.Exists(htmlPath))
                    Process.Start("file:///" + htmlPath.Replace("\\", "/") + "#bot");
                else
                    Process.Start(currentUrl);
            }
            catch (Exception ex)
            {
                SetNote("Không mở được trình duyệt: " + ex.Message, Color.FromArgb(248, 113, 113));
            }
        }

        private void SetNote(string text, Color color)
        {
            lblNote.Text = text;
            lblNote.ForeColor = color;
        }

        private void LoadAutoStartState()
        {
            try
            {
                using (RegistryKey rk = Registry.CurrentUser.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", false))
                {
                    if (rk != null && rk.GetValue("Z8_Server_Mini") != null)
                        chkAutoStart.Checked = true;
                }
            }
            catch { }
        }

        private void ToggleAutoStart(bool enable)
        {
            try
            {
                using (RegistryKey rk = Registry.CurrentUser.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", true))
                {
                    if (rk != null)
                    {
                        if (enable) rk.SetValue("Z8_Server_Mini", "\"" + Application.ExecutablePath + "\"");
                        else rk.DeleteValue("Z8_Server_Mini", false);
                    }
                }
            }
            catch { }
        }
    }
}
