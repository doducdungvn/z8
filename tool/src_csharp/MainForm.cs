using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace Z8BotController
{
    public class MainForm : Form
    {
        // UI Controls - Header
        private Label lblHeaderTitle;
        private Label lblStatusBadge;
        private RadioButton rdoCloudServer;
        private RadioButton rdoLocalServer;
        private Button btnStartBot;
        private Button btnStopBot;
        private Button btnRefreshAll;

        // Tabs
        private TabControl tabControlMain;
        private TabPage tabApprove;
        private TabPage tabBoard;
        private TabPage tabPrice;
        private TabPage tabConfig;

        // Tab 1: Duyệt Tin
        private ListView lvMessages;
        private RichTextBox txtMsgDetail;
        private Button btnApproveOne;
        private Button btnApproveAll;
        private Button btnRejectOne;
        private Button btnRefreshMsg;
        private Button btnExportMessagesCsv;
        private ComboBox cboFilterStatus;
        private Label lblMsgSummary;
        private int lastPendingMsgCount = -1;
        private int consecutiveDisconnects = 0;

        // Tab 2: Bảng Cược
        private Label lblTotalBet;
        private Label lblTotalRetain;
        private Label lblTotalForward;
        private ListView lvBoardDetails;
        private ComboBox cboBoardCategory;
        private Button btnBalanceBoard;
        private Button btnSettleBoard;
        private Button btnClearBoard;
        private Button btnRefreshBoard;
        private Button btnExportBoardCsv;

        // Tab 3: Setup Giá Khách & Thầu
        private ComboBox cboPriceTarget;
        private TextBox txtPriceDeCost;
        private TextBox txtPriceDeReward;
        private TextBox txtPriceLoCost;
        private TextBox txtPriceLoReward;
        private TextBox txtPrice3cCost;
        private TextBox txtPrice3cReward;
        private TextBox txtPriceXien2;
        private TextBox txtPriceXien3;
        private TextBox txtPriceXien4;
        private Button btnSavePrice;
        private Button btnDeleteCustomPrice;
        private ListView lvClientPrices;
        private Dictionary<string, object> customClientPrices = new Dictionary<string, object>();

        // Tab 4: Hệ Thống
        // 1. Kết nối & Phân quyền
        private TextBox txtBackendUrl;
        private Button btnApplyBackendUrl;
        private Button btnQuickCloud;
        private Button btnQuickLocal;
        private Button btnQuickLan;
        private Label lblMyIpInfo;
        private TextBox txtBotToken;
        private Button btnToggleTokenView;
        private Button btnTestToken;
        private TextBox txtOwnerId;
        private Button btnChangePassword;
        private TextBox txtContractorId;
        private Button btnShowChatUsers;
        private Button btnTestContractor;
        private TextBox txtAllowedSenders;
        private Button btnManageShareholders;
        private List<Dictionary<string, object>> shareholdersList = new List<Dictionary<string, object>>();
        private Button btnSaveConnectSection;

        // 2. Mức giữ lại
        private RadioButton rdoRetainMoney;
        private RadioButton rdoRetainPercent;
        private RadioButton rdoRetainDeMoneyLoPct;
        private RadioButton rdoRetainDePctLoMoney;
        private TextBox txtRetainDe;
        private TextBox txtRetainLo;
        private TextBox txtRetain3c;
        private TextBox txtRetainXien;
        private CheckBox chkRetainUseBranch;
        private TextBox txtBranchDe;
        private TextBox txtBranchLo;
        private TextBox txtBranch3c;
        private TextBox txtBranchXien;
        private Button btnSaveRetainSection;

        // 3. Chế độ & Bảo mật dấu vết
        private RadioButton rdoModeInstant;
        private RadioButton rdoModeBatch;
        private CheckBox chkAutoReply;
        private CheckBox chkAutoForwardExcess;
        private CheckBox chkCheckRecipientAck;
        private CheckBox chkForwardContractorToOwner;
        private CheckBox chkForwardClientToOwner;

        private CheckBox chkOkDetailClient;
        private CheckBox chkOkDetailContractor;
        private CheckBox chkCancelDetailClient;
        private CheckBox chkCancelDetailContractor;

        private TextBox txtBetFilterKeywords;

        // Giới hạn số
        private CheckBox chkNumberLimitEnabled;
        private RadioButton rdoLimitGlobal;
        private RadioButton rdoLimitClient;
        private TextBox txtLimitDefaultDe;
        private TextBox txtLimitDefaultLo;
        private TextBox txtLimitDefault3c;
        private TextBox txtLimitDefaultXien;
        private TextBox txtNumberLimitRules;
        private Label lblRuleCount;

        // 4. Giờ khóa cược & Dọn dẹp
        private CheckBox chkCutoffDe;
        private NumericUpDown numCutoffDeH;
        private NumericUpDown numCutoffDeM;
        private CheckBox chkCutoffLo;
        private NumericUpDown numCutoffLoH;
        private NumericUpDown numCutoffLoM;
        private CheckBox chkCutoffAdminBypass;

        private NumericUpDown numHistoryHours;
        private Button btnCleanHistoryNow;
        private Button btnBackupToTelegram;
        private NumericUpDown numTelegramCleanupHours;

        private Button btnSaveAllConfig;

        // Footer & Log
        private RichTextBox txtLog;
        private CheckBox chkAutoStartWin;
        private CheckBox chkMinimizeToTray;
        private NotifyIcon trayIcon;
        private ContextMenuStrip trayMenu;

        private System.Windows.Forms.Timer autoRefreshTimer;
        private bool isExiting = false;

        [System.Runtime.InteropServices.DllImport("kernel32.dll", CharSet = System.Runtime.InteropServices.CharSet.Auto, SetLastError = true)]
        private static extern uint SetThreadExecutionState(uint esFlags);

        private const uint ES_CONTINUOUS = 0x80000000;
        private const uint ES_SYSTEM_REQUIRED = 0x00000001;
        private const uint ES_DISPLAY_REQUIRED = 0x00000002;

        public MainForm()
        {
            InitializeComponent();
            SetupTray();
            SetupAutoStart();

            try
            {
                SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED);
            }
            catch { }

            autoRefreshTimer = new System.Windows.Forms.Timer();
            autoRefreshTimer.Interval = 6000;
            autoRefreshTimer.Tick += delegate { RefreshStatus(); };
            autoRefreshTimer.Start();

            this.Shown += delegate
            {
                ThreadPool.QueueUserWorkItem(delegate
                {
                    string myIp = GetPrimaryLocalIp();
                    string subnet = GetSubnetPrefix(myIp);
                    SafeInvoke(delegate
                    {
                        if (lblMyIpInfo != null)
                            lblMyIpInfo.Text = "IP máy: " + myIp + " (Dải " + subnet + "x)";
                    });
                    ApiClient.Login(ApiClient.AdminPassword);
                    SafeInvoke(delegate { RefreshAll(); });
                });
            };
        }

        private void SafeInvoke(Action act)
        {
            if (this.IsDisposed) return;
            try
            {
                if (!this.IsHandleCreated) return;
                if (this.InvokeRequired) this.BeginInvoke(act);
                else act();
            }
            catch { }
        }

        private void InitializeComponent()
        {
            this.Text = "☆ Z8™ - TRUNG TÂM ĐIỀU HÀNH & QUẢN TRỊ TELEGRAM BOT CHUYÊN NGHIỆP ☆";
            this.Size = new Size(1260, 860);
            this.MinimumSize = new Size(1100, 750);
            this.StartPosition = FormStartPosition.CenterScreen;
            this.Font = new Font("Segoe UI", 9.25f, FontStyle.Regular);
            this.BackColor = Color.FromArgb(243, 244, 246);

            try
            {
                this.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            }
            catch { }

            // ================= HEADER PANEL =================
            Panel pnlHeader = new Panel
            {
                Dock = DockStyle.Top,
                Height = 65,
                BackColor = Color.FromArgb(15, 23, 42),
                Padding = new Padding(12, 10, 12, 10)
            };

            lblHeaderTitle = new Label
            {
                Text = "☆ Z8™ TELEGRAM BOT CONTROLLER",
                Font = new Font("Segoe UI", 12f, FontStyle.Bold),
                ForeColor = Color.White,
                Location = new Point(12, 18),
                AutoSize = true
            };

            lblStatusBadge = new Label
            {
                Text = "● ĐANG KẾT NỐI...",
                Font = new Font("Segoe UI", 9.25f, FontStyle.Bold),
                ForeColor = Color.FromArgb(250, 204, 21),
                BackColor = Color.FromArgb(30, 41, 59),
                Location = new Point(330, 17),
                Padding = new Padding(8, 4, 8, 4),
                AutoSize = true
            };

            FlowLayoutPanel pnlHeaderRight = new FlowLayoutPanel
            {
                Dock = DockStyle.Right,
                AutoSize = true,
                FlowDirection = FlowDirection.LeftToRight,
                WrapContents = false,
                Padding = new Padding(0, 12, 10, 0)
            };

            rdoCloudServer = new RadioButton
            {
                Text = "🌐 Render Cloud",
                Checked = true,
                ForeColor = Color.FromArgb(56, 189, 248),
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                AutoSize = true,
                Margin = new Padding(0, 5, 12, 0),
                Cursor = Cursors.Hand
            };
            rdoCloudServer.CheckedChanged += delegate
            {
                if (rdoCloudServer.Checked)
                {
                    ApiClient.BaseUrl = ApiClient.CloudUrl;
                    txtBackendUrl.Text = ApiClient.CloudUrl;
                    Log("Đã đổi kết nối sang: Render Cloud (" + ApiClient.CloudUrl + ")", Color.Teal);
                    RefreshAll();
                }
            };

            rdoLocalServer = new RadioButton
            {
                Text = "💻 Cục Bộ (5005)",
                ForeColor = Color.FromArgb(148, 163, 184),
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                AutoSize = true,
                Margin = new Padding(0, 5, 15, 0),
                Cursor = Cursors.Hand
            };
            rdoLocalServer.CheckedChanged += delegate
            {
                if (rdoLocalServer.Checked)
                {
                    ApiClient.BaseUrl = ApiClient.LocalUrl;
                    txtBackendUrl.Text = ApiClient.LocalUrl;
                    Log("Đã đổi kết nối sang: Cục bộ (" + ApiClient.LocalUrl + ")", Color.Teal);
                    ThreadPool.QueueUserWorkItem(delegate
                    {
                        EnsureLocalBackend();
                        RefreshAll();
                    });
                }
            };

            btnStartBot = new Button
            {
                Text = "▶ Bật Bot",
                BackColor = Color.FromArgb(22, 163, 74),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(115, 32),
                Margin = new Padding(0, 0, 8, 0),
                Cursor = Cursors.Hand
            };
            btnStartBot.FlatAppearance.BorderSize = 0;
            btnStartBot.Click += delegate { DoStartBot(); };

            btnStopBot = new Button
            {
                Text = "⏹ Dừng Bot",
                BackColor = Color.FromArgb(220, 38, 38),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(115, 32),
                Margin = new Padding(0, 0, 8, 0),
                Cursor = Cursors.Hand
            };
            btnStopBot.FlatAppearance.BorderSize = 0;
            btnStopBot.Click += delegate { DoStopBot(); };

            btnRefreshAll = new Button
            {
                Text = "🔄 Làm Mới",
                BackColor = Color.FromArgb(37, 99, 235),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(95, 32),
                Margin = new Padding(0, 0, 0, 0),
                Cursor = Cursors.Hand
            };
            btnRefreshAll.FlatAppearance.BorderSize = 0;
            btnRefreshAll.Click += delegate { RefreshAll(); };

            pnlHeaderRight.Controls.AddRange(new Control[] {
                rdoCloudServer, rdoLocalServer, btnStartBot, btnStopBot, btnRefreshAll
            });

            pnlHeader.Controls.Add(lblHeaderTitle);
            pnlHeader.Controls.Add(lblStatusBadge);
            pnlHeader.Controls.Add(pnlHeaderRight);

            // ================= FOOTER / LOG PANEL =================
            Panel pnlFooter = new Panel
            {
                Dock = DockStyle.Bottom,
                Height = 145,
                BackColor = Color.White,
                Padding = new Padding(12, 6, 12, 6)
            };

            Panel pnlFooterTop = new Panel
            {
                Dock = DockStyle.Top,
                Height = 26
            };

            Label lblLogTitle = new Label
            {
                Text = "Nhật ký hoạt động trực tiếp (Live Logs):",
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                ForeColor = Color.FromArgb(71, 85, 105),
                Dock = DockStyle.Left,
                AutoSize = true,
                Padding = new Padding(0, 4, 0, 0)
            };

            FlowLayoutPanel pnlFooterOptions = new FlowLayoutPanel
            {
                Dock = DockStyle.Right,
                AutoSize = true,
                FlowDirection = FlowDirection.LeftToRight,
                WrapContents = false
            };

            chkAutoStartWin = new CheckBox
            {
                Text = "Khởi động cùng Windows",
                AutoSize = true,
                Font = new Font("Segoe UI", 8.5f),
                Margin = new Padding(0, 2, 20, 0),
                Cursor = Cursors.Hand
            };
            chkAutoStartWin.CheckedChanged += delegate { OnAutoStartChanged(); };

            chkMinimizeToTray = new CheckBox
            {
                Text = "Ẩn xuống khay đồng hồ khi đóng [X]",
                Checked = true,
                AutoSize = true,
                Font = new Font("Segoe UI", 8.5f),
                Margin = new Padding(0, 2, 0, 0),
                Cursor = Cursors.Hand
            };

            pnlFooterOptions.Controls.Add(chkAutoStartWin);
            pnlFooterOptions.Controls.Add(chkMinimizeToTray);

            pnlFooterTop.Controls.Add(lblLogTitle);
            pnlFooterTop.Controls.Add(pnlFooterOptions);

            txtLog = new RichTextBox
            {
                Dock = DockStyle.Fill,
                BackColor = Color.FromArgb(15, 23, 42),
                ForeColor = Color.FromArgb(226, 232, 240),
                Font = new Font("Consolas", 9f),
                ReadOnly = true,
                BorderStyle = BorderStyle.None
            };

            pnlFooter.Controls.Add(txtLog);
            pnlFooter.Controls.Add(pnlFooterTop);

            // ================= MAIN TABS =================
            tabControlMain = new TabControl
            {
                Dock = DockStyle.Fill,
                Font = new Font("Segoe UI", 9.5f, FontStyle.Bold),
                Padding = new Point(18, 8)
            };

            tabApprove = new TabPage("  📋 1. Duyệt Tin Cược  ");
            tabBoard = new TabPage("  📊 2. Bảng Cược & Cân Bảng  ");
            tabPrice = new TabPage("  💰 3. Setup Giá Khách & Thầu  ");
            tabConfig = new TabPage("  ⚙️ 4. Hệ Thống  ");

            BuildTabApprove();
            BuildTabBoard();
            BuildTabPrice();
            BuildTabConfig();

            tabControlMain.TabPages.AddRange(new TabPage[] {
                tabApprove, tabBoard, tabPrice, tabConfig
            });

            this.Controls.Add(tabControlMain);
            this.Controls.Add(pnlFooter);
            this.Controls.Add(pnlHeader);

            this.FormClosing += MainForm_FormClosing;
        }

        // =========================================================================
        // TAB 1: DUYỆT TIN CƯỢC
        // =========================================================================
        private void BuildTabApprove()
        {
            tabApprove.BackColor = Color.White;
            tabApprove.Padding = new Padding(12);

            Panel pnlTopBar = new Panel { Dock = DockStyle.Top, Height = 44 };

            btnApproveOne = new Button
            {
                Text = "✔ Duyệt Tin Đang Chọn",
                BackColor = Color.FromArgb(22, 163, 74),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(165, 32),
                Location = new Point(0, 4),
                Cursor = Cursors.Hand
            };
            btnApproveOne.FlatAppearance.BorderSize = 0;
            btnApproveOne.Click += delegate { DoApproveSelected(); };

            btnApproveAll = new Button
            {
                Text = "✔ Duyệt Tất Cả",
                BackColor = Color.FromArgb(16, 185, 129),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(115, 32),
                Location = new Point(175, 4),
                Cursor = Cursors.Hand
            };
            btnApproveAll.FlatAppearance.BorderSize = 0;
            btnApproveAll.Click += delegate { DoApproveAll(); };

            btnRejectOne = new Button
            {
                Text = "✖ Từ Chối Tin",
                BackColor = Color.FromArgb(220, 38, 38),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(110, 32),
                Location = new Point(300, 4),
                Cursor = Cursors.Hand
            };
            btnRejectOne.FlatAppearance.BorderSize = 0;
            btnRejectOne.Click += delegate { DoRejectSelected(); };

            btnRefreshMsg = new Button
            {
                Text = "🔄 Tải Lại",
                BackColor = Color.FromArgb(100, 116, 139),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(88, 32),
                Location = new Point(420, 4),
                Cursor = Cursors.Hand
            };
            btnRefreshMsg.FlatAppearance.BorderSize = 0;
            btnRefreshMsg.Click += delegate { LoadMessages(); };

            btnExportMessagesCsv = new Button
            {
                Text = "📥 Xuất Excel",
                BackColor = Color.FromArgb(14, 165, 233),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(105, 32),
                Location = new Point(515, 4),
                Cursor = Cursors.Hand
            };
            btnExportMessagesCsv.FlatAppearance.BorderSize = 0;
            btnExportMessagesCsv.Click += delegate { ExportListViewToCsv(lvMessages, "Tin_Cuoc_Z8_" + DateTime.Now.ToString("yyyyMMdd_HHmmss") + ".csv"); };

            cboFilterStatus = new ComboBox
            {
                DropDownStyle = ComboBoxStyle.DropDownList,
                Location = new Point(630, 7),
                Size = new Size(140, 26),
                Font = new Font("Segoe UI", 9f)
            };
            cboFilterStatus.Items.AddRange(new object[] { "Tất cả tin", "Chờ duyệt (Pending)", "Đã duyệt (Approved)", "Từ chối (Rejected)" });
            cboFilterStatus.SelectedIndex = 0;
            cboFilterStatus.SelectedIndexChanged += delegate { LoadMessages(); };

            lblMsgSummary = new Label
            {
                Text = "Chờ duyệt: 0 tin | Trạng thái: Đang kiểm tra",
                ForeColor = Color.FromArgb(30, 41, 59),
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Location = new Point(785, 11),
                AutoSize = true
            };

            pnlTopBar.Controls.AddRange(new Control[] {
                btnApproveOne, btnApproveAll, btnRejectOne, btnRefreshMsg, btnExportMessagesCsv, cboFilterStatus, lblMsgSummary
            });

            SplitContainer splitMsg = new SplitContainer
            {
                Dock = DockStyle.Fill,
                Orientation = Orientation.Horizontal,
                SplitterDistance = 330
            };

            lvMessages = new ListView
            {
                Dock = DockStyle.Fill,
                View = View.Details,
                FullRowSelect = true,
                GridLines = true,
                Font = new Font("Segoe UI", 9.25f)
            };
            lvMessages.Columns.Add("Mã Tin", 80);
            lvMessages.Columns.Add("Khách Gửi", 140);
            lvMessages.Columns.Add("Thời Gian", 135);
            lvMessages.Columns.Add("Trạng Thái", 115);
            lvMessages.Columns.Add("Tiền Đánh (k)", 105);
            lvMessages.Columns.Add("Nội Dung Tin", 500);
            lvMessages.SelectedIndexChanged += LvMessages_SelectedIndexChanged;

            Panel pnlDetail = new Panel { Dock = DockStyle.Fill };
            Label lblDetailTitle = new Label
            {
                Text = "Chi tiết nội dung tin cược được chọn:",
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                ForeColor = Color.FromArgb(71, 85, 105),
                Dock = DockStyle.Top,
                Height = 24
            };
            txtMsgDetail = new RichTextBox
            {
                Dock = DockStyle.Fill,
                ReadOnly = true,
                BackColor = Color.FromArgb(248, 250, 252),
                Font = new Font("Consolas", 10f),
                BorderStyle = BorderStyle.FixedSingle
            };
            pnlDetail.Controls.Add(txtMsgDetail);
            pnlDetail.Controls.Add(lblDetailTitle);

            splitMsg.Panel1.Controls.Add(lvMessages);
            splitMsg.Panel2.Controls.Add(pnlDetail);

            tabApprove.Controls.Add(splitMsg);
            tabApprove.Controls.Add(pnlTopBar);
        }

        // =========================================================================
        // TAB 2: BẢNG CƯỢC & CÂN BẢNG
        // =========================================================================
        private void BuildTabBoard()
        {
            tabBoard.BackColor = Color.White;
            tabBoard.Padding = new Padding(12);

            Panel pnlBoardCards = new Panel { Dock = DockStyle.Top, Height = 80 };

            Panel cardTotal = CreateStatCard("TỔNG TIỀN CƯỢC", "0 đ", Color.FromArgb(37, 99, 235), 0);
            Panel cardRetain = CreateStatCard("GIỮ LẠI (TỔNG)", "0 đ", Color.FromArgb(22, 163, 74), 245);
            Panel cardForward = CreateStatCard("CHUYỂN THẦU", "0 đ", Color.FromArgb(217, 119, 6), 490);

            lblTotalBet = (Label)cardTotal.Controls[1];
            lblTotalRetain = (Label)cardRetain.Controls[1];
            lblTotalForward = (Label)cardForward.Controls[1];

            btnBalanceBoard = new Button
            {
                Text = "⚖ Cân Bảng Lại",
                BackColor = Color.FromArgb(79, 70, 229),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                Size = new Size(120, 32),
                Location = new Point(750, 6),
                Cursor = Cursors.Hand
            };
            btnBalanceBoard.FlatAppearance.BorderSize = 0;
            btnBalanceBoard.Click += delegate { DoBalanceBoard(); };

            btnSettleBoard = new Button
            {
                Text = "🧾 Chốt Sổ & Tính Tiền",
                BackColor = Color.FromArgb(13, 148, 136),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                Size = new Size(145, 32),
                Location = new Point(880, 6),
                Cursor = Cursors.Hand
            };
            btnSettleBoard.FlatAppearance.BorderSize = 0;
            btnSettleBoard.Click += delegate { DoSettleBoard(); };

            btnClearBoard = new Button
            {
                Text = "🗑 Xóa Trắng Bảng",
                BackColor = Color.FromArgb(239, 68, 68),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                Size = new Size(130, 32),
                Location = new Point(1035, 6),
                Cursor = Cursors.Hand
            };
            btnClearBoard.FlatAppearance.BorderSize = 0;
            btnClearBoard.Click += delegate { DoClearBoard(); };

            cboBoardCategory = new ComboBox
            {
                DropDownStyle = ComboBoxStyle.DropDownList,
                Location = new Point(750, 44),
                Size = new Size(160, 26),
                Font = new Font("Segoe UI", 9f)
            };
            cboBoardCategory.Items.AddRange(new object[] { "Tất cả các loại", "Đề (Đặc biệt)", "Lô (2 số)", "3 Càng (3C)", "Xiên (2-3-4)" });
            cboBoardCategory.SelectedIndex = 0;
            cboBoardCategory.SelectedIndexChanged += delegate { LoadBoard(); };

            btnRefreshBoard = new Button
            {
                Text = "🔄 Làm Mới Bảng",
                BackColor = Color.FromArgb(100, 116, 139),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                Size = new Size(130, 28),
                Location = new Point(920, 43),
                Cursor = Cursors.Hand
            };
            btnRefreshBoard.FlatAppearance.BorderSize = 0;
            btnRefreshBoard.Click += delegate { LoadBoard(); };

            btnExportBoardCsv = new Button
            {
                Text = "📥 Xuất Excel Bảng",
                BackColor = Color.FromArgb(14, 165, 233),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold),
                Size = new Size(130, 28),
                Location = new Point(1060, 43),
                Cursor = Cursors.Hand
            };
            btnExportBoardCsv.FlatAppearance.BorderSize = 0;
            btnExportBoardCsv.Click += delegate { ExportListViewToCsv(lvBoardDetails, "Bang_Cuoc_Z8_" + DateTime.Now.ToString("yyyyMMdd_HHmmss") + ".csv"); };

            pnlBoardCards.Controls.AddRange(new Control[] {
                cardTotal, cardRetain, cardForward,
                btnBalanceBoard, btnSettleBoard, btnClearBoard,
                cboBoardCategory, btnRefreshBoard, btnExportBoardCsv
            });

            lvBoardDetails = new ListView
            {
                Dock = DockStyle.Fill,
                View = View.Details,
                FullRowSelect = true,
                GridLines = true,
                Font = new Font("Segoe UI", 9.25f)
            };
            lvBoardDetails.Columns.Add("Thể Loại", 110);
            lvBoardDetails.Columns.Add("Con Số / Cặp Xiên", 160);
            lvBoardDetails.Columns.Add("Tổng Đánh", 130);
            lvBoardDetails.Columns.Add("Giữ Lại", 130);
            lvBoardDetails.Columns.Add("Chuyển Thầu", 130);
            lvBoardDetails.Columns.Add("Tỷ Lệ Giữ (%)", 110);
            lvBoardDetails.Columns.Add("Ghi Chú", 220);

            tabBoard.Controls.Add(lvBoardDetails);
            tabBoard.Controls.Add(pnlBoardCards);
        }

        private Panel CreateStatCard(string title, string value, Color accentColor, int left)
        {
            Panel card = new Panel
            {
                Size = new Size(230, 70),
                Location = new Point(left, 0),
                BackColor = Color.FromArgb(248, 250, 252),
                BorderStyle = BorderStyle.FixedSingle
            };

            Label lblTitle = new Label
            {
                Text = title,
                Font = new Font("Segoe UI", 8f, FontStyle.Bold),
                ForeColor = Color.FromArgb(100, 116, 139),
                Location = new Point(12, 10),
                AutoSize = true
            };

            Label lblVal = new Label
            {
                Text = value,
                Font = new Font("Segoe UI", 13f, FontStyle.Bold),
                ForeColor = accentColor,
                Location = new Point(12, 30),
                AutoSize = true
            };

            card.Controls.Add(lblTitle);
            card.Controls.Add(lblVal);
            return card;
        }

        // =========================================================================
        // TAB 3: SETUP GIÁ KHÁCH & THẦU
        // =========================================================================
        private void BuildTabPrice()
        {
            tabPrice.BackColor = Color.White;
            tabPrice.Padding = new Padding(16);

            Panel pnlPriceTop = new Panel { Dock = DockStyle.Top, Height = 48 };

            Label lblTarget = new Label
            {
                Text = "Chọn Đối Tượng Cần Cài Đặt Giá:",
                Font = new Font("Segoe UI", 9.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(15, 23, 42),
                Location = new Point(0, 12),
                AutoSize = true
            };

            cboPriceTarget = new ComboBox
            {
                Location = new Point(230, 8),
                Size = new Size(350, 28),
                Font = new Font("Segoe UI", 9.5f, FontStyle.Bold),
                DropDownStyle = ComboBoxStyle.DropDown
            };
            cboPriceTarget.Items.Add("[Thầu Chung - Mặc định cho tất cả khách]");
            cboPriceTarget.SelectedIndex = 0;
            cboPriceTarget.SelectedIndexChanged += delegate { OnPriceTargetChanged(); };

            Button btnRefreshPriceTargets = new Button
            {
                Text = "🔄 Nạp Lại DS Khách",
                BackColor = Color.FromArgb(100, 116, 139),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Size = new Size(140, 28),
                Location = new Point(590, 8),
                Cursor = Cursors.Hand
            };
            btnRefreshPriceTargets.FlatAppearance.BorderSize = 0;
            btnRefreshPriceTargets.Click += delegate { LoadConfig(); };

            pnlPriceTop.Controls.AddRange(new Control[] { lblTarget, cboPriceTarget, btnRefreshPriceTargets });

            // Split Container: Trên là Form nhập giá, Dưới là Danh sách giá riêng các khách
            SplitContainer splitPrice = new SplitContainer
            {
                Dock = DockStyle.Fill,
                Orientation = Orientation.Horizontal,
                SplitterDistance = 330
            };

            Panel pnlPriceInputs = new Panel { Dock = DockStyle.Fill, AutoScroll = true };

            GroupBox gbDe = new GroupBox { Text = "1. Giải Đặc Biệt (Đề)", Location = new Point(5, 5), Size = new Size(540, 95), Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            Label l1 = new Label { Text = "Giá 1k Đề (VNĐ):", Location = new Point(20, 32), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPriceDeCost = new TextBox { Text = "0.72", Location = new Point(150, 29), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };
            Label l2 = new Label { Text = "Tỷ lệ Ăn (1k ăn):", Location = new Point(280, 32), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPriceDeReward = new TextBox { Text = "70", Location = new Point(400, 29), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };
            gbDe.Controls.AddRange(new Control[] { l1, txtPriceDeCost, l2, txtPriceDeReward });

            GroupBox gbLo = new GroupBox { Text = "2. Lô (2 Số)", Location = new Point(5, 105), Size = new Size(540, 95), Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            Label l3 = new Label { Text = "Giá 1 Điểm Lô (k):", Location = new Point(20, 32), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPriceLoCost = new TextBox { Text = "21.8", Location = new Point(150, 29), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };
            Label l4 = new Label { Text = "1 Điểm Ăn (k):", Location = new Point(280, 32), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPriceLoReward = new TextBox { Text = "80", Location = new Point(400, 29), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };
            gbLo.Controls.AddRange(new Control[] { l3, txtPriceLoCost, l4, txtPriceLoReward });

            GroupBox gb3c = new GroupBox { Text = "3. Ba Càng (3C)", Location = new Point(5, 205), Size = new Size(540, 95), Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            Label l5 = new Label { Text = "Giá 1k 3C (VNĐ):", Location = new Point(20, 32), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPrice3cCost = new TextBox { Text = "0.70", Location = new Point(150, 29), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };
            Label l6 = new Label { Text = "Tỷ lệ Ăn (1k ăn):", Location = new Point(280, 32), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPrice3cReward = new TextBox { Text = "400", Location = new Point(400, 29), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };
            gb3c.Controls.AddRange(new Control[] { l5, txtPrice3cCost, l6, txtPrice3cReward });

            GroupBox gbXien = new GroupBox { Text = "4. Xiên (2 - 3 - 4)", Location = new Point(570, 5), Size = new Size(520, 205), Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            Label l7 = new Label { Text = "Xiên 2 (1k ăn):", Location = new Point(20, 38), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPriceXien2 = new TextBox { Text = "10", Location = new Point(150, 35), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };

            Label l8 = new Label { Text = "Xiên 3 (1k ăn):", Location = new Point(20, 82), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPriceXien3 = new TextBox { Text = "40", Location = new Point(150, 79), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };

            Label l9 = new Label { Text = "Xiên 4 (1k ăn):", Location = new Point(20, 126), AutoSize = true, Font = new Font("Segoe UI", 9f) };
            txtPriceXien4 = new TextBox { Text = "100", Location = new Point(150, 123), Size = new Size(90, 24), Font = new Font("Segoe UI", 9f) };
            gbXien.Controls.AddRange(new Control[] { l7, txtPriceXien2, l8, txtPriceXien3, l9, txtPriceXien4 });

            btnSavePrice = new Button
            {
                Text = "💾 LƯU BẢNG GIÁ NÀY",
                BackColor = Color.FromArgb(22, 163, 74),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 10f, FontStyle.Bold),
                Size = new Size(240, 42),
                Location = new Point(570, 230),
                Cursor = Cursors.Hand
            };
            btnSavePrice.FlatAppearance.BorderSize = 0;
            btnSavePrice.Click += delegate { DoSavePrice(); };

            btnDeleteCustomPrice = new Button
            {
                Text = "🗑 XÓA GIÁ RIÊNG (DÙNG GIÁ CHUNG)",
                BackColor = Color.FromArgb(220, 38, 38),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(270, 42),
                Location = new Point(820, 230),
                Cursor = Cursors.Hand
            };
            btnDeleteCustomPrice.FlatAppearance.BorderSize = 0;
            btnDeleteCustomPrice.Click += delegate { DoDeleteCustomPrice(); };

            pnlPriceInputs.Controls.AddRange(new Control[] {
                gbDe, gbLo, gb3c, gbXien, btnSavePrice, btnDeleteCustomPrice
            });

            // Panel dưới: Danh sách các khách có bảng giá riêng
            Panel pnlPriceList = new Panel { Dock = DockStyle.Fill };
            Label lblListTitle = new Label
            {
                Text = "Danh Sách Khách Hàng Đang Có Bảng Giá Riêng (Nhấp đúp chuột để chỉnh sửa):",
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(71, 85, 105),
                Dock = DockStyle.Top,
                Height = 24
            };

            lvClientPrices = new ListView
            {
                Dock = DockStyle.Fill,
                View = View.Details,
                FullRowSelect = true,
                GridLines = true,
                Font = new Font("Segoe UI", 9f)
            };
            lvClientPrices.Columns.Add("Khách / Thầu", 180);
            lvClientPrices.Columns.Add("Giá 1k Đề", 100);
            lvClientPrices.Columns.Add("Ăn Đề (1k ăn)", 110);
            lvClientPrices.Columns.Add("Giá 1 Điểm Lô", 110);
            lvClientPrices.Columns.Add("Ăn Lô (1đ ăn)", 110);
            lvClientPrices.Columns.Add("Giá 3C", 100);
            lvClientPrices.Columns.Add("Ăn 3C", 100);
            lvClientPrices.Columns.Add("Ăn Xiên (2/3/4)", 150);
            lvClientPrices.DoubleClick += LvClientPrices_DoubleClick;

            pnlPriceList.Controls.Add(lvClientPrices);
            pnlPriceList.Controls.Add(lblListTitle);

            splitPrice.Panel1.Controls.Add(pnlPriceInputs);
            splitPrice.Panel2.Controls.Add(pnlPriceList);

            tabPrice.Controls.Add(splitPrice);
            tabPrice.Controls.Add(pnlPriceTop);
        }

        // =========================================================================
        // TAB 4: HỆ THỐNG
        // =========================================================================
        private void BuildTabConfig()
        {
            tabConfig.BackColor = Color.White;
            tabConfig.AutoScroll = true;
            tabConfig.Padding = new Padding(16);

            // ================= 1. KẾT NỐI MÁY CHỦ & PHÂN QUYỀN =================
            GroupBox gbConnect = new GroupBox
            {
                Text = "⚡ 1. KẾT NỐI MÁY CHỦ & PHÂN QUYỀN",
                Location = new Point(16, 12),
                Size = new Size(570, 280),
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(2, 132, 199)
            };

            Label lUrl = new Label { Text = "🌐 Địa chỉ Máy Chủ Backend:", Location = new Point(15, 24), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtBackendUrl = new TextBox { Text = ApiClient.CloudUrl, Location = new Point(15, 44), Size = new Size(420, 24), Font = new Font("Segoe UI", 9f) };

            btnApplyBackendUrl = new Button
            {
                Text = "🔗 Kết nối",
                BackColor = Color.FromArgb(15, 23, 42),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Size = new Size(105, 25),
                Location = new Point(445, 43),
                Cursor = Cursors.Hand
            };
            btnApplyBackendUrl.FlatAppearance.BorderSize = 0;
            btnApplyBackendUrl.Click += delegate
            {
                ApiClient.BaseUrl = txtBackendUrl.Text.Trim();
                Log("Đã đổi địa chỉ backend sang: " + ApiClient.BaseUrl, Color.Teal);
                RefreshAll();
            };

            btnQuickCloud = new Button { Text = "☁ Render Cloud", Size = new Size(110, 24), Location = new Point(15, 72), Font = new Font("Segoe UI", 8f, FontStyle.Bold), BackColor = Color.FromArgb(224, 242, 254), FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnQuickCloud.FlatAppearance.BorderSize = 0;
            btnQuickCloud.Click += delegate { rdoCloudServer.Checked = true; };

            btnQuickLocal = new Button { Text = "💻 Cục bộ (5005)", Size = new Size(110, 24), Location = new Point(135, 72), Font = new Font("Segoe UI", 8f, FontStyle.Bold), BackColor = Color.FromArgb(241, 245, 249), FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnQuickLocal.FlatAppearance.BorderSize = 0;
            btnQuickLocal.Click += delegate { rdoLocalServer.Checked = true; };

            btnQuickLan = new Button { Text = "🔍 Tự Quét Tìm Bot LAN", Size = new Size(150, 24), Location = new Point(255, 72), Font = new Font("Segoe UI", 8f, FontStyle.Bold), BackColor = Color.FromArgb(224, 231, 255), ForeColor = Color.FromArgb(67, 56, 202), FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnQuickLan.FlatAppearance.BorderSize = 0;
            btnQuickLan.Click += delegate { DoScanLanServer(); };

            lblMyIpInfo = new Label { Text = "📡 Đang dò dải mạng...", Location = new Point(415, 76), AutoSize = true, Font = new Font("Segoe UI", 8f, FontStyle.Italic), ForeColor = Color.FromArgb(100, 116, 139) };

            Label lToken = new Label { Text = "Telegram Bot Token:*", Location = new Point(15, 102), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtBotToken = new TextBox { Location = new Point(15, 122), Size = new Size(440, 24), Font = new Font("Segoe UI", 9f), UseSystemPasswordChar = true };

            btnToggleTokenView = new Button { Text = "👁", Size = new Size(35, 24), Location = new Point(460, 122), FlatStyle = FlatStyle.Flat, Font = new Font("Segoe UI", 8f), Cursor = Cursors.Hand };
            btnToggleTokenView.Click += delegate { txtBotToken.UseSystemPasswordChar = !txtBotToken.UseSystemPasswordChar; };

            btnTestToken = new Button { Text = "⚡ Test", Size = new Size(50, 24), Location = new Point(500, 122), FlatStyle = FlatStyle.Flat, Font = new Font("Segoe UI", 8f, FontStyle.Bold), BackColor = Color.FromArgb(2, 132, 199), ForeColor = Color.White, Cursor = Cursors.Hand };
            btnTestToken.FlatAppearance.BorderSize = 0;
            btnTestToken.Click += delegate { DoTestToken(); };

            Label lOwner = new Label { Text = "👑 Chủ Bot (Owner Chat ID hoặc @username):*", Location = new Point(15, 152), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtOwnerId = new TextBox { Text = "@Zeng86", Location = new Point(15, 172), Size = new Size(250, 24), Font = new Font("Segoe UI", 9f) };

            btnChangePassword = new Button { Text = "🔑 Đổi MK", Size = new Size(80, 24), Location = new Point(275, 172), Font = new Font("Segoe UI", 8f, FontStyle.Bold), BackColor = Color.FromArgb(217, 119, 6), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnChangePassword.FlatAppearance.BorderSize = 0;
            btnChangePassword.Click += delegate { DoChangeAdminPassword(); };

            btnManageShareholders = new Button { Text = "🤝 Cổ Đông (0%)", Size = new Size(185, 24), Location = new Point(365, 172), Font = new Font("Segoe UI", 8f, FontStyle.Bold), BackColor = Color.FromArgb(5, 150, 105), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnManageShareholders.FlatAppearance.BorderSize = 0;
            btnManageShareholders.Click += delegate { DoManageShareholders(); };

            Label lTarget = new Label { Text = "Người nhận cược thừa (Chủ thầu):*", Location = new Point(15, 202), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtContractorId = new TextBox { Text = "7715286942", Location = new Point(15, 222), Size = new Size(250, 24), Font = new Font("Segoe UI", 9f) };

            btnShowChatUsers = new Button { Text = "👥 Đã Chat", Size = new Size(80, 24), Location = new Point(275, 222), Font = new Font("Segoe UI", 8f, FontStyle.Bold), BackColor = Color.FromArgb(2, 132, 199), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnShowChatUsers.FlatAppearance.BorderSize = 0;
            btnShowChatUsers.Click += delegate { DoShowChatUsers(); };

            btnTestContractor = new Button { Text = "✈ Gửi Thử", Size = new Size(80, 24), Location = new Point(365, 222), Font = new Font("Segoe UI", 8f, FontStyle.Bold), BackColor = Color.FromArgb(79, 70, 229), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnTestContractor.FlatAppearance.BorderSize = 0;
            btnTestContractor.Click += delegate { DoTestContractor(); };

            Label lSenders = new Label { Text = "Khách được phép gửi (Allowed Senders):", Location = new Point(15, 252), AutoSize = true, Font = new Font("Segoe UI", 8.5f), ForeColor = Color.FromArgb(100, 116, 139) };
            txtAllowedSenders = new TextBox { Text = "@congty987, @Zeng86", Location = new Point(255, 250), Size = new Size(295, 24), Font = new Font("Segoe UI", 8.5f) };

            btnSaveConnectSection = new Button
            {
                Text = "💾 Lưu Kết Nối & Phân Quyền",
                BackColor = Color.FromArgb(2, 132, 199),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                Size = new Size(185, 26),
                Location = new Point(365, 248),
                Cursor = Cursors.Hand
            };
            btnSaveConnectSection.FlatAppearance.BorderSize = 0;
            btnSaveConnectSection.Click += delegate { DoSaveConfig(); };

            gbConnect.Controls.AddRange(new Control[] {
                lUrl, txtBackendUrl, btnApplyBackendUrl, btnQuickCloud, btnQuickLocal, btnQuickLan, lblMyIpInfo,
                lToken, txtBotToken, btnToggleTokenView, btnTestToken,
                lOwner, txtOwnerId, btnChangePassword, btnManageShareholders,
                lTarget, txtContractorId, btnShowChatUsers, btnTestContractor,
                lSenders, txtAllowedSenders, btnSaveConnectSection
            });

            // ================= 2. CẤU HÌNH MỨC GIỮ LẠI CHO BOT =================
            GroupBox gbRetain = new GroupBox
            {
                Text = "🛡️ 2. CẤU HÌNH MỨC GIỮ LẠI CHO BOT",
                Location = new Point(600, 12),
                Size = new Size(610, 280),
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(180, 83, 9)
            };

            Label lRetainType = new Label { Text = "Loại tính:", Location = new Point(15, 24), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            rdoRetainMoney = new RadioButton { Text = "Tiền (k / đ)", Location = new Point(85, 22), AutoSize = true, Font = new Font("Segoe UI", 8.75f), Cursor = Cursors.Hand };
            rdoRetainPercent = new RadioButton { Text = "Phần trăm (%)", Location = new Point(190, 22), AutoSize = true, Font = new Font("Segoe UI", 8.75f), Cursor = Cursors.Hand };
            rdoRetainDeMoneyLoPct = new RadioButton { Text = "Đề tiền - Lô %", Location = new Point(315, 22), AutoSize = true, Font = new Font("Segoe UI", 8.75f), Cursor = Cursors.Hand };
            rdoRetainDePctLoMoney = new RadioButton { Text = "Đề % - Lô tiền", Checked = true, Location = new Point(440, 22), AutoSize = true, Font = new Font("Segoe UI", 8.75f, FontStyle.Bold), ForeColor = Color.FromArgb(2, 132, 199), Cursor = Cursors.Hand };

            Label lRDe = new Label { Text = "Giữ Đề:", Location = new Point(15, 60), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtRetainDe = new TextBox { Text = "70", Location = new Point(80, 57), Size = new Size(55, 24), Font = new Font("Segoe UI", 9f) };

            Label lRLo = new Label { Text = "Giữ Lô:", Location = new Point(155, 60), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtRetainLo = new TextBox { Text = "6", Location = new Point(220, 57), Size = new Size(55, 24), Font = new Font("Segoe UI", 9f) };

            Label lR3c = new Label { Text = "Giữ 3C:", Location = new Point(295, 60), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtRetain3c = new TextBox { Text = "0", Location = new Point(360, 57), Size = new Size(55, 24), Font = new Font("Segoe UI", 9f) };

            Label lRXien = new Label { Text = "Giữ Xiên:", Location = new Point(435, 60), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtRetainXien = new TextBox { Text = "0", Location = new Point(510, 57), Size = new Size(55, 24), Font = new Font("Segoe UI", 9f) };

            chkRetainUseBranch = new CheckBox
            {
                Text = "☑ Bật giới hạn (Mức trần Đề/3C/X & Nhánh Lô)",
                Checked = true,
                Location = new Point(15, 95),
                AutoSize = true,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(2, 132, 199),
                Cursor = Cursors.Hand
            };

            Label lBDe = new Label { Text = "Tối đa Đề (k):", Location = new Point(15, 130), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtBranchDe = new TextBox { Text = "17", Location = new Point(110, 127), Size = new Size(60, 24), Font = new Font("Segoe UI", 9f) };

            Label lBLo = new Label { Text = "Nh. Lô (đ):", Location = new Point(185, 130), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtBranchLo = new TextBox { Text = "0", Location = new Point(265, 127), Size = new Size(60, 24), Font = new Font("Segoe UI", 9f) };

            Label lB3c = new Label { Text = "Tối đa 3C:", Location = new Point(340, 130), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtBranch3c = new TextBox { Text = "0", Location = new Point(415, 127), Size = new Size(60, 24), Font = new Font("Segoe UI", 9f) };

            Label lBX = new Label { Text = "Tối đa Xiên:", Location = new Point(490, 130), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            txtBranchXien = new TextBox { Text = "0", Location = new Point(555, 127), Size = new Size(45, 24), Font = new Font("Segoe UI", 9f) };

            btnSaveRetainSection = new Button
            {
                Text = "💾 Lưu Mức Giữ Lại",
                BackColor = Color.FromArgb(217, 119, 6),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Size = new Size(160, 30),
                Location = new Point(440, 170),
                Cursor = Cursors.Hand
            };
            btnSaveRetainSection.FlatAppearance.BorderSize = 0;
            btnSaveRetainSection.Click += delegate { DoSaveConfig(); };

            gbRetain.Controls.AddRange(new Control[] {
                lRetainType, rdoRetainMoney, rdoRetainPercent, rdoRetainDeMoneyLoPct, rdoRetainDePctLoMoney,
                lRDe, txtRetainDe, lRLo, txtRetainLo, lR3c, txtRetain3c, lRXien, txtRetainXien,
                chkRetainUseBranch, lBDe, txtBranchDe, lBLo, txtBranchLo, lB3c, txtBranch3c, lBX, txtBranchXien,
                btnSaveRetainSection
            });

            // ================= 3. CHẾ ĐỘ & BẢO MẬT DẤU VẾT =================
            GroupBox gbMode = new GroupBox
            {
                Text = "⚙️ 3. CHẾ ĐỘ & BẢO MẬT DẤU VẾT",
                Location = new Point(16, 300),
                Size = new Size(570, 520),
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(2, 132, 199)
            };

            rdoModeInstant = new RadioButton { Text = "🔘 Bắn cược tức thì", Checked = true, Location = new Point(15, 24), AutoSize = true, Font = new Font("Segoe UI", 9f, FontStyle.Bold), ForeColor = Color.FromArgb(30, 41, 59), Cursor = Cursors.Hand };
            rdoModeBatch = new RadioButton { Text = "🔘 Gom bảng (Bắn thủ công)", Location = new Point(230, 24), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59), Cursor = Cursors.Hand };

            chkAutoReply = new CheckBox { Text = "☑ Tự động nhắn tin 'Ok' xác nhận cho khách", Checked = true, Location = new Point(15, 52), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            chkAutoForwardExcess = new CheckBox { Text = "☑ Tự động bắn cược thừa cho chủ thầu", Checked = true, Location = new Point(15, 76), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            chkCheckRecipientAck = new CheckBox { Text = "☑ Cảnh báo nếu chủ thầu chưa nhận (sau 3 phút)", Checked = true, Location = new Point(15, 100), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            chkForwardContractorToOwner = new CheckBox { Text = "☑ Forward tin nhắn từ Chủ thầu về Telegram Chủ Bot", Checked = true, Location = new Point(15, 124), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            chkForwardClientToOwner = new CheckBox { Text = "☑ Forward tin nhắn Khách ↔ Bot (tin khách + tin bot trả lời) về Telegram Chủ Bot", Checked = true, Location = new Point(15, 148), AutoSize = true, Font = new Font("Segoe UI", 9f, FontStyle.Bold), ForeColor = Color.FromArgb(180, 83, 9) };

            Label lOkSection = new Label { Text = "🟢 KHI BOT NHẮN 'OK' TIN CƯỢC:", Location = new Point(15, 178), AutoSize = true, Font = new Font("Segoe UI", 8.75f, FontStyle.Bold), ForeColor = Color.FromArgb(22, 163, 74) };
            chkOkDetailClient = new CheckBox { Text = "Kèm diễn giải con số cược & giá tiền khi Ok cho Khách", Location = new Point(25, 200), AutoSize = true, Font = new Font("Segoe UI", 8.5f), ForeColor = Color.FromArgb(71, 85, 105) };
            chkOkDetailContractor = new CheckBox { Text = "Kèm diễn giải con số cược & giá tiền khi Ok cho Chủ thầu", Location = new Point(25, 222), AutoSize = true, Font = new Font("Segoe UI", 8.5f), ForeColor = Color.FromArgb(71, 85, 105) };

            Label lCancelSection = new Label { Text = "🔴 KHI KHÁCH HỦY TIN CƯỢC:", Location = new Point(15, 250), AutoSize = true, Font = new Font("Segoe UI", 8.75f, FontStyle.Bold), ForeColor = Color.FromArgb(220, 38, 38) };
            chkCancelDetailClient = new CheckBox { Text = "Kèm diễn giải con số cược khi nhắn cho Khách", Checked = true, Location = new Point(25, 272), AutoSize = true, Font = new Font("Segoe UI", 8.5f), ForeColor = Color.FromArgb(71, 85, 105) };
            chkCancelDetailContractor = new CheckBox { Text = "Kèm diễn giải con số cược khi báo cho Chủ thầu", Location = new Point(25, 294), AutoSize = true, Font = new Font("Segoe UI", 8.5f), ForeColor = Color.FromArgb(71, 85, 105) };

            Label lFilterTitle = new Label { Text = "🚩 BỘ LỌC CƯỢC CẤM NHẬN:", Location = new Point(15, 324), AutoSize = true, Font = new Font("Segoe UI", 8.75f, FontStyle.Bold), ForeColor = Color.FromArgb(194, 65, 12) };
            txtBetFilterKeywords = new TextBox { Location = new Point(15, 346), Size = new Size(535, 24), Font = new Font("Segoe UI", 9f) };
            Label lFilterGuide = new Label { Text = "Tự động tách số cấm ra trả lại khách kèm tiền xác, các số khác vẫn nhận bình thường.", Location = new Point(15, 372), AutoSize = true, Font = new Font("Segoe UI", 8f, FontStyle.Italic), ForeColor = Color.FromArgb(100, 116, 139) };

            gbMode.Controls.AddRange(new Control[] {
                rdoModeInstant, rdoModeBatch,
                chkAutoReply, chkAutoForwardExcess, chkCheckRecipientAck,
                chkForwardContractorToOwner, chkForwardClientToOwner,
                lOkSection, chkOkDetailClient, chkOkDetailContractor,
                lCancelSection, chkCancelDetailClient, chkCancelDetailContractor,
                lFilterTitle, txtBetFilterKeywords, lFilterGuide
            });

            // ================= 4. GIỚI HẠN TIỀN ĐÁNH & GIỜ KHÓA CƯỢC =================
            GroupBox gbRulesAndCutoff = new GroupBox
            {
                Text = "🚫 4. GIỚI HẠN CON SỐ & GIỜ KHÓA CƯỢC",
                Location = new Point(600, 300),
                Size = new Size(610, 520),
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(194, 65, 12)
            };

            chkNumberLimitEnabled = new CheckBox
            {
                Text = "Bật giới hạn tiền đánh theo con số",
                Checked = true,
                Location = new Point(15, 24),
                AutoSize = true,
                Font = new Font("Segoe UI", 9.25f, FontStyle.Bold),
                ForeColor = Color.FromArgb(180, 83, 9),
                Cursor = Cursors.Hand
            };

            Label lScope = new Label { Text = "Phạm vi áp dụng (chọn 1 trong 2):", Location = new Point(15, 52), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            rdoLimitGlobal = new RadioButton { Text = "🔘 Giới hạn tổng cả bảng", Location = new Point(220, 50), AutoSize = true, Font = new Font("Segoe UI", 9f, FontStyle.Bold), ForeColor = Color.FromArgb(2, 132, 199), Cursor = Cursors.Hand };
            rdoLimitClient = new RadioButton { Text = "🔘 Giới hạn từng khách", Checked = true, Location = new Point(410, 50), AutoSize = true, Font = new Font("Segoe UI", 9f, FontStyle.Bold), ForeColor = Color.FromArgb(2, 132, 199), Cursor = Cursors.Hand };

            Label lDefDe = new Label { Text = "Đề (k/con):", Location = new Point(15, 79), AutoSize = true, Font = new Font("Segoe UI", 8.25f, FontStyle.Bold), ForeColor = Color.FromArgb(180, 83, 9) };
            txtLimitDefaultDe = new TextBox { Text = "0", Location = new Point(88, 76), Size = new Size(55, 22), Font = new Font("Segoe UI", 8.5f) };
            Label lDefLo = new Label { Text = "Lô (đ/con):", Location = new Point(152, 79), AutoSize = true, Font = new Font("Segoe UI", 8.25f, FontStyle.Bold), ForeColor = Color.FromArgb(180, 83, 9) };
            txtLimitDefaultLo = new TextBox { Text = "0", Location = new Point(223, 76), Size = new Size(55, 22), Font = new Font("Segoe UI", 8.5f) };
            Label lDef3c = new Label { Text = "3C (k/con):", Location = new Point(288, 79), AutoSize = true, Font = new Font("Segoe UI", 8.25f, FontStyle.Bold), ForeColor = Color.FromArgb(180, 83, 9) };
            txtLimitDefault3c = new TextBox { Text = "0", Location = new Point(358, 76), Size = new Size(55, 22), Font = new Font("Segoe UI", 8.5f) };
            Label lDefXien = new Label { Text = "Xiên (k/cặp):", Location = new Point(422, 79), AutoSize = true, Font = new Font("Segoe UI", 8.25f, FontStyle.Bold), ForeColor = Color.FromArgb(180, 83, 9) };
            txtLimitDefaultXien = new TextBox { Text = "0", Location = new Point(505, 76), Size = new Size(55, 22), Font = new Font("Segoe UI", 8.5f) };

            Label lRuleGuide = new Label { Text = "Luật riêng theo từng số (ưu tiên đè mức chung ở trên): loại các_số x số_tiền", Location = new Point(15, 102), AutoSize = true, Font = new Font("Segoe UI", 8.25f, FontStyle.Italic), ForeColor = Color.FromArgb(100, 116, 139) };

            txtNumberLimitRules = new TextBox
            {
                Multiline = true,
                ScrollBars = ScrollBars.Vertical,
                Location = new Point(15, 121),
                Size = new Size(575, 99),
                Font = new Font("Consolas", 9.25f),
                Text = "de tong 7x50\r\nde 36.63x100\r\nlo 12x50\r\n3c 123x20\r\nxien 12-34x50"
            };
            txtNumberLimitRules.TextChanged += delegate { UpdateRuleCount(); };

            lblRuleCount = new Label { Text = "✓ Đã nhận diện 0 luật giới hạn số", Location = new Point(15, 226), AutoSize = true, Font = new Font("Segoe UI", 8.75f, FontStyle.Bold), ForeColor = Color.FromArgb(22, 163, 74) };

            // Giờ khóa nhận cược
            Label lCutoffTitle = new Label { Text = "⏰ GIỜ KHÓA NHẬN CƯỢC (ĐỀ & LÔ):", Location = new Point(15, 255), AutoSize = true, Font = new Font("Segoe UI", 8.75f, FontStyle.Bold), ForeColor = Color.FromArgb(180, 83, 9) };

            chkCutoffDe = new CheckBox { Text = "Khóa Đề:", Location = new Point(25, 280), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            numCutoffDeH = new NumericUpDown { Minimum = 0, Maximum = 23, Value = 18, Location = new Point(115, 278), Size = new Size(45, 24), Font = new Font("Segoe UI", 9f) };
            Label lColon1 = new Label { Text = ":", Location = new Point(165, 280), AutoSize = true, Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            numCutoffDeM = new NumericUpDown { Minimum = 0, Maximum = 59, Value = 25, Location = new Point(180, 278), Size = new Size(45, 24), Font = new Font("Segoe UI", 9f) };

            chkCutoffLo = new CheckBox { Text = "Khóa Lô:", Location = new Point(265, 280), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            numCutoffLoH = new NumericUpDown { Minimum = 0, Maximum = 23, Value = 18, Location = new Point(350, 278), Size = new Size(45, 24), Font = new Font("Segoe UI", 9f) };
            Label lColon2 = new Label { Text = ":", Location = new Point(400, 280), AutoSize = true, Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            numCutoffLoM = new NumericUpDown { Minimum = 0, Maximum = 59, Value = 10, Location = new Point(415, 278), Size = new Size(45, 24), Font = new Font("Segoe UI", 9f) };

            chkCutoffAdminBypass = new CheckBox { Text = "Chủ bot & Admin tự động bỏ qua giờ khóa cược & khóa hủy tin", Location = new Point(25, 310), AutoSize = true, Font = new Font("Segoe UI", 8.5f), ForeColor = Color.FromArgb(71, 85, 105) };

            Label lCutoffNote = new Label { Text = "Đến giờ đã đặt, khách gửi cược sẽ được bot báo 'Hết giờ'. Qua 12h đêm (00:00), bot tự mở lại.", Location = new Point(25, 335), AutoSize = true, Font = new Font("Segoe UI", 8f, FontStyle.Italic), ForeColor = Color.FromArgb(100, 116, 139) };

            // Dọn dẹp
            Label lClean1 = new Label { Text = "🗑 Xóa lịch sử tin cược cũ sau (giờ):", Location = new Point(15, 368), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            numHistoryHours = new NumericUpDown { Minimum = 0, Maximum = 720, Value = 24, Location = new Point(235, 365), Size = new Size(60, 24), Font = new Font("Segoe UI", 9f) };

            btnCleanHistoryNow = new Button { Text = "🗑 Dọn ngay", Size = new Size(95, 26), Location = new Point(305, 364), Font = new Font("Segoe UI", 8.5f, FontStyle.Bold), BackColor = Color.FromArgb(239, 68, 68), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnCleanHistoryNow.FlatAppearance.BorderSize = 0;
            btnCleanHistoryNow.Click += delegate { DoCleanHistoryNow(); };

            btnBackupToTelegram = new Button { Text = "☁️ Gửi Backup Telegram", Size = new Size(165, 26), Location = new Point(410, 364), Font = new Font("Segoe UI", 8.5f, FontStyle.Bold), BackColor = Color.FromArgb(14, 165, 233), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
            btnBackupToTelegram.FlatAppearance.BorderSize = 0;
            btnBackupToTelegram.Click += delegate { DoBackupToTelegram(); };

            Label lClean2 = new Label { Text = "🕐 Xóa dấu vết tin Telegram sau (giờ):", Location = new Point(15, 400), AutoSize = true, Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(30, 41, 59) };
            numTelegramCleanupHours = new NumericUpDown { Minimum = 0, Maximum = 720, Value = 36, Location = new Point(235, 398), Size = new Size(60, 24), Font = new Font("Segoe UI", 9f) };

            btnSaveAllConfig = new Button
            {
                Text = "💾 LƯU TOÀN BỘ CẤU HÌNH HỆ THỐNG",
                BackColor = Color.FromArgb(2, 132, 199),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 11f, FontStyle.Bold),
                Size = new Size(575, 45),
                Location = new Point(15, 455),
                Cursor = Cursors.Hand
            };
            btnSaveAllConfig.FlatAppearance.BorderSize = 0;
            btnSaveAllConfig.Click += delegate { DoSaveConfig(); };

            gbRulesAndCutoff.Controls.AddRange(new Control[] {
                chkNumberLimitEnabled, lScope, rdoLimitGlobal, rdoLimitClient,
                lDefDe, txtLimitDefaultDe, lDefLo, txtLimitDefaultLo,
                lDef3c, txtLimitDefault3c, lDefXien, txtLimitDefaultXien,
                lRuleGuide, txtNumberLimitRules, lblRuleCount,
                lCutoffTitle, chkCutoffDe, numCutoffDeH, lColon1, numCutoffDeM,
                chkCutoffLo, numCutoffLoH, lColon2, numCutoffLoM,
                chkCutoffAdminBypass, lCutoffNote,
                lClean1, numHistoryHours, btnCleanHistoryNow, btnBackupToTelegram,
                lClean2, numTelegramCleanupHours,
                btnSaveAllConfig
            });

            tabConfig.Controls.AddRange(new Control[] {
                gbConnect, gbRetain, gbMode, gbRulesAndCutoff
            });
        }

        // =========================================================================
        // SYSTEM TRAY & AUTO START
        // =========================================================================
        private void SetupTray()
        {
            trayMenu = new ContextMenuStrip();
            trayMenu.Items.Add("☆ Mở Bảng Quản Trị Bot", null, delegate { ShowFromTray(); });
            trayMenu.Items.Add("▶ Khởi Động Bot", null, delegate { DoStartBot(); });
            trayMenu.Items.Add("⏹ Dừng Bot", null, delegate { DoStopBot(); });
            trayMenu.Items.Add("-");
            trayMenu.Items.Add("❌ Thoát Hoàn Toàn", null, delegate { QuitApplication(); });

            Icon appIco = SystemIcons.Application;
            try
            {
                appIco = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            }
            catch { }

            trayIcon = new NotifyIcon
            {
                Text = "Z8™ Telegram Bot Controller",
                Icon = appIco,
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

        private void QuitApplication()
        {
            isExiting = true;
            if (trayIcon != null) trayIcon.Visible = false;
            Application.Exit();
        }

        private void MainForm_FormClosing(object sender, FormClosingEventArgs e)
        {
            if (!isExiting && chkMinimizeToTray != null && chkMinimizeToTray.Checked)
            {
                e.Cancel = true;
                this.Hide();
                trayIcon.ShowBalloonTip(2000, "Z8™ Bot Controller", "Phần mềm đang chạy ngầm ở khay đồng hồ để duy trì Bot 24/7.", ToolTipIcon.Info);
            }
            else
            {
                try { SetThreadExecutionState(ES_CONTINUOUS); } catch { }
            }
        }

        private void SetupAutoStart()
        {
            try
            {
                using (RegistryKey rk = Registry.CurrentUser.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", false))
                {
                    if (rk != null && rk.GetValue("Z8_Telegram_Bot_Tool") != null)
                    {
                        chkAutoStartWin.Checked = true;
                    }
                }
            }
            catch { }
        }

        private void OnAutoStartChanged()
        {
            try
            {
                using (RegistryKey rk = Registry.CurrentUser.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", true))
                {
                    if (rk == null) return;
                    if (chkAutoStartWin.Checked)
                    {
                        rk.SetValue("Z8_Telegram_Bot_Tool", "\"" + Application.ExecutablePath + "\"");
                    }
                    else
                    {
                        rk.DeleteValue("Z8_Telegram_Bot_Tool", false);
                    }
                }
            }
            catch (Exception ex)
            {
                Log("Lỗi thiết lập khởi động cùng Windows: " + ex.Message, Color.Red);
            }
        }

        // =========================================================================
        // API ACTIONS & BACKGROUND TASKS
        // =========================================================================
        public void Log(string msg, Color? color = null)
        {
            if (txtLog.InvokeRequired)
            {
                txtLog.Invoke(new Action<string, Color?>(Log), msg, color);
                return;
            }

            string timestamp = DateTime.Now.ToString("HH:mm:ss");
            txtLog.SelectionStart = txtLog.TextLength;
            txtLog.SelectionLength = 0;
            txtLog.SelectionColor = color ?? Color.FromArgb(226, 232, 240);
            txtLog.AppendText("[" + timestamp + "] " + msg + "\r\n");
            txtLog.ScrollToCaret();
        }

        private void RefreshAll()
        {
            ThreadPool.QueueUserWorkItem(delegate
            {
                RefreshStatus();
                LoadConfig();
                LoadMessages();
                LoadBoard();
            });
        }

        private void EnsureLocalBackend()
        {
            try
            {
                var test = ApiClient.Get("/api/bot/status", 1500);
                if (test != null && test.ContainsKey("running"))
                {
                    // Nếu cổng 5005 đã chạy, tự động bật bot nếu đang dừng
                    if (!Convert.ToBoolean(test["running"]))
                    {
                        ApiClient.Post("/api/bot/start", new { });
                    }
                    return;
                }
            }
            catch { }

            Log("Cổng 5005 chưa chạy, đang tự động kích hoạt Backend Python ngầm...", Color.Yellow);
            try
            {
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                string lkDir = baseDir;
                if (Path.GetFileName(baseDir.TrimEnd('\\', '/')).Equals("tool", StringComparison.OrdinalIgnoreCase))
                {
                    lkDir = Path.GetFullPath(Path.Combine(baseDir, ".."));
                }
                string appPy = Path.Combine(lkDir, @"telegram_bot\app.py");
                string botDir = Path.Combine(lkDir, "telegram_bot");

                if (!File.Exists(appPy))
                {
                    appPy = @"C:\inetpub\wwwroot\lk\telegram_bot\app.py";
                    botDir = @"C:\inetpub\wwwroot\lk\telegram_bot";
                }

                string userProf = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                string[] pyCandidates = new string[] {
                    Path.Combine(userProf, @"AppData\Local\Programs\Python\Python313\python.exe"),
                    Path.Combine(userProf, @"AppData\Local\Programs\Python\Python312\python.exe"),
                    Path.Combine(userProf, @"AppData\Local\Programs\Python\Python311\python.exe"),
                    @"C:\Python313\python.exe",
                    @"C:\Python312\python.exe",
                    "python.exe"
                };

                string pyExe = "python.exe";
                foreach (var c in pyCandidates)
                {
                    if (File.Exists(c)) { pyExe = c; break; }
                }

                var psi = new System.Diagnostics.ProcessStartInfo();
                psi.FileName = pyExe;
                psi.Arguments = "\"" + appPy + "\"";
                psi.WorkingDirectory = botDir;
                psi.CreateNoWindow = true;
                psi.UseShellExecute = false;
                System.Diagnostics.Process.Start(psi);

                Thread.Sleep(2000);
                Log("Backend Cục bộ (Port 5005) đã kích hoạt thành công! Đang tự động bật Bot...", Color.LightGreen);

                // TỰ ĐỘNG BẬT BOT LUÔN SAU KHI KHỞI CHẠY BACKEND
                ApiClient.Post("/api/bot/start", new { });
                RefreshStatus();
            }
            catch (Exception ex)
            {
                Log("Không thể tự kích hoạt Backend Cục bộ: " + ex.Message, Color.OrangeRed);
            }
        }

        private void RefreshStatus()
        {
            var res = ApiClient.Get("/api/bot/status", 10000);
            SafeInvoke(delegate
            {
                if (res != null && (res.ContainsKey("running") || res.ContainsKey("is_running") || res.ContainsKey("bot_mode")))
                {
                    consecutiveDisconnects = 0;
                    bool isRunning = false;
                    if (res.ContainsKey("running")) isRunning = Convert.ToBoolean(res["running"]);
                    else if (res.ContainsKey("is_running")) isRunning = Convert.ToBoolean(res["is_running"]);

                    string mode = res.ContainsKey("bot_mode") ? Convert.ToString(res["bot_mode"]) : "auto";
                    bool isActive = isRunning && mode.ToLower() == "auto";
                    int pendingCount = res.ContainsKey("pending_count") ? Convert.ToInt32(res["pending_count"]) : 0;

                    if (isActive)
                    {
                        lblStatusBadge.Text = "● BOT ĐANG BẬT (" + mode.ToUpper() + ")";
                        lblStatusBadge.ForeColor = Color.FromArgb(34, 197, 94);

                        // ĐỔI TRẠNG THÁI NÚT BẤM KHI BẬT THÀNH CÔNG
                        btnStartBot.Text = "🟢 ĐANG BẬT";
                        btnStartBot.BackColor = Color.FromArgb(22, 163, 74);
                        btnStopBot.Text = "🔴 Tắt (Treo tin)";
                        btnStopBot.BackColor = Color.FromArgb(220, 38, 38);
                    }
                    else
                    {
                        lblStatusBadge.Text = "■ BOT ĐÃ DỪNG (" + mode.ToUpper() + ")";
                        lblStatusBadge.ForeColor = Color.FromArgb(239, 68, 68);

                        // ĐỔI TRẠNG THÁI NÚT BẤM KHI BOT DỪNG
                        btnStartBot.Text = "▶ Bật Bot";
                        btnStartBot.BackColor = Color.FromArgb(34, 197, 94);
                        btnStopBot.Text = "■ ĐÃ DỪNG";
                        btnStopBot.BackColor = Color.FromArgb(100, 116, 139);
                    }

                    lblMsgSummary.Text = string.Format("Chờ duyệt: {0} tin | Trạng thái: {1}", pendingCount, isActive ? "Đang bật (Auto)" : "Đã dừng (Manual)");
                }
                else
                {
                    lblStatusBadge.Text = "⚠ MẤT KẾT NỐI SERVER";
                    lblStatusBadge.ForeColor = Color.FromArgb(239, 68, 68);
                    btnStartBot.Text = "▶ Bật Bot";
                    btnStopBot.Text = "⏹ Dừng Bot";

                    consecutiveDisconnects++;
                    if (rdoLocalServer != null && rdoLocalServer.Checked && consecutiveDisconnects >= 2)
                    {
                        consecutiveDisconnects = 0;
                        Log("⚡ Watchdog: Phát hiện Backend Cục bộ mất kết nối, đang tự động phục hồi...", Color.Orange);
                        ThreadPool.QueueUserWorkItem(delegate { EnsureLocalBackend(); });
                    }
                }
            });
        }

        private void DoStartBot()
        {
            Log("Đang gửi yêu cầu khởi động Bot...", Color.Yellow);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/start", new { });
                SafeInvoke(delegate
                {
                    bool ok = false;
                    string botName = "";
                    if (res != null)
                    {
                        if (res.ContainsKey("success") && Convert.ToBoolean(res["success"])) ok = true;
                        else if (res.ContainsKey("bot_mode") && Convert.ToString(res["bot_mode"]) == "auto") ok = true;
                        else if (res.ContainsKey("info") || res.ContainsKey("running")) ok = true;

                        if (res.ContainsKey("info"))
                        {
                            var info = res["info"] as Dictionary<string, object>;
                            if (info != null && info.ContainsKey("username"))
                                botName = "(@" + info["username"] + ")";
                        }
                    }

                    if (ok)
                    {
                        Log("✓ Bot Telegram " + botName + " đã được BẬT thành công (Chế độ tự động)!", Color.LightGreen);
                        RefreshStatus();
                    }
                    else
                    {
                        string err = res != null && res.ContainsKey("error") ? Convert.ToString(res["error"]) : "Máy chủ không phản hồi!";
                        Log("Khởi động Bot thất bại: " + err, Color.OrangeRed);
                    }
                });
            });
        }

        private void DoStopBot()
        {
            Log("Đang gửi lệnh dừng Bot...", Color.Yellow);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/stop", new { });
                SafeInvoke(delegate
                {
                    bool ok = false;
                    if (res != null)
                    {
                        if (res.ContainsKey("success") && Convert.ToBoolean(res["success"])) ok = true;
                        else if (res.ContainsKey("status") && Convert.ToString(res["status"]) == "stopped") ok = true;
                        else if (res.ContainsKey("bot_mode") && Convert.ToString(res["bot_mode"]) == "manual") ok = true;
                    }

                    if (ok)
                    {
                        Log("■ Bot đã dừng (Chuyển sang chế độ Treo tin / Thủ công)!", Color.Orange);
                    }
                    else
                    {
                        Log("■ Đã gửi lệnh dừng Bot!", Color.Orange);
                    }
                    RefreshStatus();
                });
            });
        }

        private void LoadMessages()
        {
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Get("/api/bot/messages", 12000);
                SafeInvoke(delegate
                {
                    lvMessages.Items.Clear();
                    if (res != null && res.ContainsKey("messages"))
                    {
                        var msgs = res["messages"] as ArrayList;
                        if (msgs != null)
                        {
                            int currentPending = 0;
                            string filter = cboFilterStatus.SelectedIndex == 1 ? "pending" :
                                            cboFilterStatus.SelectedIndex == 2 ? "approved" :
                                            cboFilterStatus.SelectedIndex == 3 ? "rejected" : "";

                            foreach (Dictionary<string, object> m in msgs)
                            {
                                string st = m.ContainsKey("status") ? Convert.ToString(m["status"]) : "";
                                if (st == "pending") currentPending++;
                                if (!string.IsNullOrEmpty(filter) && !st.Equals(filter, StringComparison.OrdinalIgnoreCase))
                                    continue;

                                string id = m.ContainsKey("id") ? Convert.ToString(m["id"]) : "";
                                string sender = m.ContainsKey("sender_name") ? Convert.ToString(m["sender_name"]) : "";
                                string timeStr = m.ContainsKey("timestamp") ? Convert.ToString(m["timestamp"]) : "";
                                string totalStr = m.ContainsKey("total_amount") ? Convert.ToString(m["total_amount"]) : "0";
                                string raw = m.ContainsKey("raw_text") ? Convert.ToString(m["raw_text"]) : "";

                                ListViewItem item = new ListViewItem(id);
                                item.SubItems.Add(sender);
                                item.SubItems.Add(timeStr);
                                item.SubItems.Add(st.ToUpper());
                                item.SubItems.Add(totalStr);
                                item.SubItems.Add(raw.Replace("\n", " | "));
                                item.Tag = m;

                                if (st == "pending") item.BackColor = Color.FromArgb(254, 249, 195);
                                else if (st == "approved") item.BackColor = Color.FromArgb(240, 253, 244);
                                else if (st == "rejected") item.BackColor = Color.FromArgb(254, 242, 242);

                                lvMessages.Items.Add(item);
                            }

                            if (lastPendingMsgCount >= 0 && currentPending > lastPendingMsgCount)
                            {
                                try { System.Media.SystemSounds.Asterisk.Play(); } catch { }
                            }
                            lastPendingMsgCount = currentPending;
                        }
                    }
                });
            });
        }

        private void LvMessages_SelectedIndexChanged(object sender, EventArgs e)
        {
            if (lvMessages.SelectedItems.Count > 0)
            {
                var item = lvMessages.SelectedItems[0];
                var m = item.Tag as Dictionary<string, object>;
                if (m != null)
                {
                    StringBuilder sb = new StringBuilder();
                    sb.AppendLine("ID: " + (m.ContainsKey("id") ? m["id"] : ""));
                    sb.AppendLine("Khách gửi: " + (m.ContainsKey("sender_name") ? m["sender_name"] : ""));
                    sb.AppendLine("Thời gian: " + (m.ContainsKey("timestamp") ? m["timestamp"] : ""));
                    sb.AppendLine("Trạng thái: " + (m.ContainsKey("status") ? m["status"] : ""));
                    sb.AppendLine("Tổng tiền: " + (m.ContainsKey("total_amount") ? m["total_amount"] : "0") + " k");
                    sb.AppendLine("--------------------------------------------------");
                    sb.AppendLine(m.ContainsKey("raw_text") ? Convert.ToString(m["raw_text"]) : "");
                    txtMsgDetail.Text = sb.ToString();
                }
            }
        }

        private void DoApproveSelected()
        {
            if (lvMessages.SelectedItems.Count == 0)
            {
                MessageBox.Show("Vui lòng chọn 1 tin nhắn để duyệt!", "Thông báo", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }
            string id = lvMessages.SelectedItems[0].Text;
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/approve", new { id = id });
                SafeInvoke(delegate
                {
                    Log("Đã duyệt tin #" + id, Color.LightGreen);
                    LoadMessages();
                    LoadBoard();
                });
            });
        }

        private void DoApproveAll()
        {
            if (MessageBox.Show("Bạn có chắc chắn muốn DUYỆT TẤT CẢ các tin đang chờ?", "Xác nhận", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
                return;

            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/approve", new { id = "all" });
                SafeInvoke(delegate
                {
                    Log("Đã duyệt toàn bộ tin chờ!", Color.LightGreen);
                    LoadMessages();
                    LoadBoard();
                });
            });
        }

        private void DoRejectSelected()
        {
            if (lvMessages.SelectedItems.Count == 0)
            {
                MessageBox.Show("Vui lòng chọn 1 tin nhắn để từ chối!", "Thông báo", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }
            string id = lvMessages.SelectedItems[0].Text;
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/reject", new { id = id });
                SafeInvoke(delegate
                {
                    Log("Đã từ chối tin #" + id, Color.OrangeRed);
                    LoadMessages();
                });
            });
        }

        private void LoadBoard()
        {
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Get("/api/bot/board", 12000);
                SafeInvoke(delegate
                {
                    if (res != null)
                    {
                        long totalBet = res.ContainsKey("total_bet") ? Convert.ToInt64(res["total_bet"]) : 0;
                        long totalRetain = res.ContainsKey("total_retain") ? Convert.ToInt64(res["total_retain"]) : 0;
                        long totalForward = res.ContainsKey("total_forward") ? Convert.ToInt64(res["total_forward"]) : 0;

                        lblTotalBet.Text = string.Format("{0:N0} k", totalBet);
                        lblTotalRetain.Text = string.Format("{0:N0} k", totalRetain);
                        lblTotalForward.Text = string.Format("{0:N0} k", totalForward);

                        lvBoardDetails.Items.Clear();
                        if (res.ContainsKey("board_items"))
                        {
                            var items = res["board_items"] as ArrayList;
                            if (items != null)
                            {
                                string catFilter = cboBoardCategory.SelectedIndex == 1 ? "de" :
                                                   cboBoardCategory.SelectedIndex == 2 ? "lo" :
                                                   cboBoardCategory.SelectedIndex == 3 ? "3c" :
                                                   cboBoardCategory.SelectedIndex == 4 ? "xien" : "";

                                foreach (Dictionary<string, object> it in items)
                                {
                                    string cat = it.ContainsKey("type") ? Convert.ToString(it["type"]) : "";
                                    if (!string.IsNullOrEmpty(catFilter) && !cat.ToLower().Contains(catFilter))
                                        continue;

                                    string num = it.ContainsKey("number") ? Convert.ToString(it["number"]) : "";
                                    double tot = it.ContainsKey("amount") ? Convert.ToDouble(it["amount"]) : 0;
                                    double ret = it.ContainsKey("retained") ? Convert.ToDouble(it["retained"]) : 0;
                                    double fwd = it.ContainsKey("forwarded") ? Convert.ToDouble(it["forwarded"]) : 0;
                                    double pct = tot > 0 ? (ret / tot * 100.0) : 0;

                                    ListViewItem lvi = new ListViewItem(cat.ToUpper());
                                    lvi.SubItems.Add(num);
                                    lvi.SubItems.Add(string.Format("{0:N1}", tot));
                                    lvi.SubItems.Add(string.Format("{0:N1}", ret));
                                    lvi.SubItems.Add(string.Format("{0:N1}", fwd));
                                    lvi.SubItems.Add(string.Format("{0:F0}%", pct));
                                    lvi.SubItems.Add(it.ContainsKey("note") ? Convert.ToString(it["note"]) : "");
                                    lvi.Tag = cat;

                                    lvBoardDetails.Items.Add(lvi);
                                }
                            }
                        }
                    }
                });
            });
        }

        private void DoBalanceBoard()
        {
            Log("Đang gửi yêu cầu cân bảng...", Color.Yellow);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/balance", new { });
                SafeInvoke(delegate
                {
                    Log("Đã cân bảng thành công!", Color.LightGreen);
                    LoadBoard();
                });
            });
        }

        private void DoSettleBoard()
        {
            if (MessageBox.Show("Bạn có chắc chắn muốn chốt sổ và tính tiền kết quả hôm nay?", "Xác nhận chốt sổ", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
                return;

            Log("Đang chốt sổ và tính thưởng KQXS...", Color.Yellow);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/settle", new { });
                SafeInvoke(delegate
                {
                    Log("Đã chốt sổ và lưu lịch sử tính tiền!", Color.LightGreen);
                    LoadBoard();
                });
            });
        }

        private void DoClearBoard()
        {
            if (MessageBox.Show("CẢNH BÁO: Thao tác này sẽ XÓA TRẮNG toàn bộ số liệu cược hôm nay!\nBạn có chắc chắn muốn xóa?", "Cảnh báo", MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes)
                return;

            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/clear_board", new { });
                SafeInvoke(delegate
                {
                    Log("Đã xóa trắng bảng cược ngày hôm nay!", Color.OrangeRed);
                    LoadBoard();
                });
            });
        }

        // =========================================================================
        // CONFIG & RULES HANDLING
        // =========================================================================
        private void LoadConfig()
        {
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Get("/api/bot/config", 12000);
                SafeInvoke(delegate
                {
                    if (res != null)
                    {
                        if (res.ContainsKey("bot_token")) txtBotToken.Text = Convert.ToString(res["bot_token"]);
                        if (res.ContainsKey("owner_chat_id")) txtOwnerId.Text = Convert.ToString(res["owner_chat_id"]);
                        if (res.ContainsKey("target_recipient")) txtContractorId.Text = Convert.ToString(res["target_recipient"]);

                        // Allowed senders & Target ComboBox
                        cboPriceTarget.Items.Clear();
                        cboPriceTarget.Items.Add("[Thầu Chung - Mặc định cho tất cả khách]");

                        if (res.ContainsKey("allowed_senders"))
                        {
                            var senders = res["allowed_senders"] as ArrayList;
                            if (senders != null)
                            {
                                List<string> list = new List<string>();
                                foreach (var s in senders)
                                {
                                    string sStr = Convert.ToString(s);
                                    list.Add(sStr);
                                    if (!cboPriceTarget.Items.Contains(sStr))
                                        cboPriceTarget.Items.Add(sStr);
                                }
                                txtAllowedSenders.Text = string.Join(", ", list.ToArray());
                            }
                        }

                        // Cổ đông (shareholders)
                        shareholdersList.Clear();
                        if (res.ContainsKey("shareholders"))
                        {
                            var shArr = res["shareholders"] as ArrayList;
                            if (shArr != null)
                            {
                                foreach (var item in shArr)
                                {
                                    var d = item as Dictionary<string, object>;
                                    if (d != null && d.ContainsKey("chat_id"))
                                    {
                                        var copy = new Dictionary<string, object>();
                                        copy["chat_id"] = Convert.ToString(d["chat_id"]);
                                        copy["name"] = d.ContainsKey("name") ? Convert.ToString(d["name"]) : "";
                                        copy["percent"] = d.ContainsKey("percent") ? Convert.ToDouble(d["percent"]) : 0.0;
                                        shareholdersList.Add(copy);
                                    }
                                }
                            }
                        }
                        UpdateShareholdersButtonLabel();

                        // Client Prices
                        if (res.ContainsKey("client_prices"))
                        {
                            customClientPrices = res["client_prices"] as Dictionary<string, object> ?? new Dictionary<string, object>();
                            foreach (var k in customClientPrices.Keys)
                            {
                                if (!cboPriceTarget.Items.Contains(k))
                                    cboPriceTarget.Items.Add(k);
                            }
                            RenderClientPricesList();
                        }

                        // Forward & Replies
                        if (res.ContainsKey("auto_reply_client"))
                            chkAutoReply.Checked = Convert.ToBoolean(res["auto_reply_client"]);
                        if (res.ContainsKey("auto_forward_excess"))
                            chkAutoForwardExcess.Checked = Convert.ToBoolean(res["auto_forward_excess"]);
                        if (res.ContainsKey("check_recipient_ack"))
                            chkCheckRecipientAck.Checked = Convert.ToBoolean(res["check_recipient_ack"]);
                        if (res.ContainsKey("forward_contractor_to_owner"))
                            chkForwardContractorToOwner.Checked = Convert.ToBoolean(res["forward_contractor_to_owner"]);
                        if (res.ContainsKey("forward_client_to_owner"))
                            chkForwardClientToOwner.Checked = Convert.ToBoolean(res["forward_client_to_owner"]);

                        // Details
                        if (res.ContainsKey("ok_detail_client"))
                            chkOkDetailClient.Checked = Convert.ToBoolean(res["ok_detail_client"]);
                        if (res.ContainsKey("ok_detail_contractor"))
                            chkOkDetailContractor.Checked = Convert.ToBoolean(res["ok_detail_contractor"]);
                        if (res.ContainsKey("cancel_detail_client"))
                            chkCancelDetailClient.Checked = Convert.ToBoolean(res["cancel_detail_client"]);
                        if (res.ContainsKey("cancel_detail_contractor"))
                            chkCancelDetailContractor.Checked = Convert.ToBoolean(res["cancel_detail_contractor"]);

                        if (res.ContainsKey("bet_filter_keywords"))
                            txtBetFilterKeywords.Text = Convert.ToString(res["bet_filter_keywords"]);

                        if (res.ContainsKey("mode"))
                        {
                            string m = Convert.ToString(res["mode"]);
                            rdoModeInstant.Checked = (m == "instant");
                            rdoModeBatch.Checked = (m == "batch");
                        }

                        // Mức giữ lại
                        if (res.ContainsKey("retain_config"))
                        {
                            var rcfg = res["retain_config"] as Dictionary<string, object>;
                            if (rcfg != null)
                            {
                                string t = rcfg.ContainsKey("retain_type") ? Convert.ToString(rcfg["retain_type"]) :
                                           rcfg.ContainsKey("type") ? Convert.ToString(rcfg["type"]) : "de_percent_lo_money";

                                rdoRetainMoney.Checked = (t == "money");
                                rdoRetainPercent.Checked = (t == "percentage" || t == "percent");
                                rdoRetainDeMoneyLoPct.Checked = (t == "de_money_lo_percent");
                                rdoRetainDePctLoMoney.Checked = (t == "de_percent_lo_money");

                                if (rcfg.ContainsKey("retain_de")) txtRetainDe.Text = Convert.ToString(rcfg["retain_de"]);
                                else if (rcfg.ContainsKey("de")) txtRetainDe.Text = Convert.ToString(rcfg["de"]);

                                if (rcfg.ContainsKey("retain_lo")) txtRetainLo.Text = Convert.ToString(rcfg["retain_lo"]);
                                else if (rcfg.ContainsKey("lo")) txtRetainLo.Text = Convert.ToString(rcfg["lo"]);

                                if (rcfg.ContainsKey("retain_3c")) txtRetain3c.Text = Convert.ToString(rcfg["retain_3c"]);
                                else if (rcfg.ContainsKey("3c")) txtRetain3c.Text = Convert.ToString(rcfg["3c"]);

                                if (rcfg.ContainsKey("retain_x")) txtRetainXien.Text = Convert.ToString(rcfg["retain_x"]);
                                else if (rcfg.ContainsKey("xien")) txtRetainXien.Text = Convert.ToString(rcfg["xien"]);

                                if (rcfg.ContainsKey("retain_use_branch"))
                                    chkRetainUseBranch.Checked = Convert.ToBoolean(rcfg["retain_use_branch"]);

                                if (rcfg.ContainsKey("branch_de")) txtBranchDe.Text = Convert.ToString(rcfg["branch_de"]);
                                if (rcfg.ContainsKey("branch_lo")) txtBranchLo.Text = Convert.ToString(rcfg["branch_lo"]);
                                if (rcfg.ContainsKey("branch_3c")) txtBranch3c.Text = Convert.ToString(rcfg["branch_3c"]);
                                if (rcfg.ContainsKey("branch_x")) txtBranchXien.Text = Convert.ToString(rcfg["branch_x"]);
                            }
                        }

                        // GIỚI HẠN SỐ
                        if (res.ContainsKey("number_limit_enabled"))
                            chkNumberLimitEnabled.Checked = Convert.ToBoolean(res["number_limit_enabled"]);

                        string scope = res.ContainsKey("number_limit_scope") ? Convert.ToString(res["number_limit_scope"]) : "client";
                        rdoLimitGlobal.Checked = (scope == "global");
                        rdoLimitClient.Checked = (scope == "client");

                        if (res.ContainsKey("number_limit_rules"))
                            txtNumberLimitRules.Text = Convert.ToString(res["number_limit_rules"]);

                        if (res.ContainsKey("number_limit_defaults"))
                        {
                            var nlDef = res["number_limit_defaults"] as Dictionary<string, object>;
                            if (nlDef != null)
                            {
                                if (nlDef.ContainsKey("de")) txtLimitDefaultDe.Text = Convert.ToString(nlDef["de"]);
                                if (nlDef.ContainsKey("lo")) txtLimitDefaultLo.Text = Convert.ToString(nlDef["lo"]);
                                if (nlDef.ContainsKey("bacang")) txtLimitDefault3c.Text = Convert.ToString(nlDef["bacang"]);
                                if (nlDef.ContainsKey("xien")) txtLimitDefaultXien.Text = Convert.ToString(nlDef["xien"]);
                            }
                        }

                        UpdateRuleCount();

                        // Cutoff
                        if (res.ContainsKey("cutoff_config"))
                        {
                            var ccfg = res["cutoff_config"] as Dictionary<string, object>;
                            if (ccfg != null)
                            {
                                if (ccfg.ContainsKey("de_enabled")) chkCutoffDe.Checked = Convert.ToBoolean(ccfg["de_enabled"]);
                                if (ccfg.ContainsKey("de_hour")) numCutoffDeH.Value = Convert.ToInt32(ccfg["de_hour"]);
                                if (ccfg.ContainsKey("de_minute")) numCutoffDeM.Value = Convert.ToInt32(ccfg["de_minute"]);

                                if (ccfg.ContainsKey("lo_enabled")) chkCutoffLo.Checked = Convert.ToBoolean(ccfg["lo_enabled"]);
                                if (ccfg.ContainsKey("lo_hour")) numCutoffLoH.Value = Convert.ToInt32(ccfg["lo_hour"]);
                                if (ccfg.ContainsKey("lo_minute")) numCutoffLoM.Value = Convert.ToInt32(ccfg["lo_minute"]);

                                if (ccfg.ContainsKey("admin_bypass")) chkCutoffAdminBypass.Checked = Convert.ToBoolean(ccfg["admin_bypass"]);
                            }
                        }

                        // Cleanups
                        if (res.ContainsKey("history_retention_hours"))
                            numHistoryHours.Value = Convert.ToDecimal(res["history_retention_hours"]);
                        if (res.ContainsKey("cleanup_after_hours"))
                            numTelegramCleanupHours.Value = Convert.ToDecimal(res["cleanup_after_hours"]);

                        // Default Price Config
                        if (res.ContainsKey("price_config"))
                        {
                            var pcfg = res["price_config"] as Dictionary<string, object>;
                            if (pcfg != null && pcfg.ContainsKey("thau"))
                            {
                                var thau = pcfg["thau"] as Dictionary<string, object>;
                                if (thau != null)
                                {
                                    if (thau.ContainsKey("rateDePayout")) txtPriceDeReward.Text = Convert.ToString(thau["rateDePayout"]);
                                    if (thau.ContainsKey("rateDeComm")) txtPriceDeCost.Text = (Convert.ToDouble(thau["rateDeComm"]) / 100.0).ToString("F2");
                                    if (thau.ContainsKey("rateLoPayout")) txtPriceLoReward.Text = Convert.ToString(thau["rateLoPayout"]);
                                    if (thau.ContainsKey("rateLoCost")) txtPriceLoCost.Text = (Convert.ToDouble(thau["rateLoCost"]) / 100.0).ToString("F1");
                                    if (thau.ContainsKey("rate3CPayout")) txtPrice3cReward.Text = Convert.ToString(thau["rate3CPayout"]);
                                    if (thau.ContainsKey("rate3CComm")) txtPrice3cCost.Text = (Convert.ToDouble(thau["rate3CComm"]) / 100.0).ToString("F2");
                                    if (thau.ContainsKey("rateXien2Payout")) txtPriceXien2.Text = Convert.ToString(thau["rateXien2Payout"]);
                                    if (thau.ContainsKey("rateXien3Payout")) txtPriceXien3.Text = Convert.ToString(thau["rateXien3Payout"]);
                                    if (thau.ContainsKey("rateXien4Payout")) txtPriceXien4.Text = Convert.ToString(thau["rateXien4Payout"]);
                                }
                            }
                        }

                        cboPriceTarget.SelectedIndex = 0;
                        Log("Đã nạp đầy đủ cấu hình hệ thống từ server.", Color.LightBlue);
                    }
                });
            });
        }

        private void RenderClientPricesList()
        {
            lvClientPrices.Items.Clear();
            if (customClientPrices == null || customClientPrices.Count == 0) return;

            foreach (var kvp in customClientPrices)
            {
                string clientKey = kvp.Key;
                var rates = kvp.Value as Dictionary<string, object>;
                if (rates == null) continue;

                ListViewItem item = new ListViewItem(clientKey);
                string deCost = rates.ContainsKey("rateDeComm") ? (Convert.ToDouble(rates["rateDeComm"]) / 100.0).ToString("F2") : "0.72";
                string dePay = rates.ContainsKey("rateDePayout") ? Convert.ToString(rates["rateDePayout"]) : "70";
                string loCost = rates.ContainsKey("rateLoCost") ? (Convert.ToDouble(rates["rateLoCost"]) / 100.0).ToString("F1") : "21.8";
                string loPay = rates.ContainsKey("rateLoPayout") ? Convert.ToString(rates["rateLoPayout"]) : "80";
                string c3Cost = rates.ContainsKey("rate3CComm") ? (Convert.ToDouble(rates["rate3CComm"]) / 100.0).ToString("F2") : "0.70";
                string c3Pay = rates.ContainsKey("rate3CPayout") ? Convert.ToString(rates["rate3CPayout"]) : "400";
                string x2 = rates.ContainsKey("rateXien2Payout") ? Convert.ToString(rates["rateXien2Payout"]) : "10";
                string x3 = rates.ContainsKey("rateXien3Payout") ? Convert.ToString(rates["rateXien3Payout"]) : "40";
                string x4 = rates.ContainsKey("rateXien4Payout") ? Convert.ToString(rates["rateXien4Payout"]) : "100";

                item.SubItems.Add(deCost);
                item.SubItems.Add(dePay);
                item.SubItems.Add(loCost);
                item.SubItems.Add(loPay);
                item.SubItems.Add(c3Cost);
                item.SubItems.Add(c3Pay);
                item.SubItems.Add(string.Format("{0} / {1} / {2}", x2, x3, x4));
                item.Tag = kvp;

                lvClientPrices.Items.Add(item);
            }
        }

        private void LvClientPrices_DoubleClick(object sender, EventArgs e)
        {
            if (lvClientPrices.SelectedItems.Count > 0)
            {
                string key = lvClientPrices.SelectedItems[0].Text;
                for (int i = 0; i < cboPriceTarget.Items.Count; i++)
                {
                    if (cboPriceTarget.Items[i].ToString().Equals(key, StringComparison.OrdinalIgnoreCase))
                    {
                        cboPriceTarget.SelectedIndex = i;
                        return;
                    }
                }
                cboPriceTarget.Text = key;
                OnPriceTargetChanged();
            }
        }

        private void OnPriceTargetChanged()
        {
            string target = cboPriceTarget.Text.Trim();
            if (target.StartsWith("[Thầu Chung") || string.IsNullOrEmpty(target))
            {
                btnDeleteCustomPrice.Enabled = false;
                btnSavePrice.Text = "💾 LƯU BẢNG GIÁ THẦU CHUNG";
            }
            else
            {
                btnDeleteCustomPrice.Enabled = true;
                btnSavePrice.Text = "💾 LƯU GIÁ CHO " + target.ToUpper();

                if (customClientPrices.ContainsKey(target))
                {
                    var rates = customClientPrices[target] as Dictionary<string, object>;
                    if (rates != null)
                    {
                        if (rates.ContainsKey("rateDePayout")) txtPriceDeReward.Text = Convert.ToString(rates["rateDePayout"]);
                        if (rates.ContainsKey("rateDeComm")) txtPriceDeCost.Text = (Convert.ToDouble(rates["rateDeComm"]) / 100.0).ToString("F2");
                        if (rates.ContainsKey("rateLoPayout")) txtPriceLoReward.Text = Convert.ToString(rates["rateLoPayout"]);
                        if (rates.ContainsKey("rateLoCost")) txtPriceLoCost.Text = (Convert.ToDouble(rates["rateLoCost"]) / 100.0).ToString("F1");
                        if (rates.ContainsKey("rate3CPayout")) txtPrice3cReward.Text = Convert.ToString(rates["rate3CPayout"]);
                        if (rates.ContainsKey("rate3CComm")) txtPrice3cCost.Text = (Convert.ToDouble(rates["rate3CComm"]) / 100.0).ToString("F2");
                        if (rates.ContainsKey("rateXien2Payout")) txtPriceXien2.Text = Convert.ToString(rates["rateXien2Payout"]);
                        if (rates.ContainsKey("rateXien3Payout")) txtPriceXien3.Text = Convert.ToString(rates["rateXien3Payout"]);
                        if (rates.ContainsKey("rateXien4Payout")) txtPriceXien4.Text = Convert.ToString(rates["rateXien4Payout"]);
                    }
                }
            }
        }

        private void DoSavePrice()
        {
            string target = cboPriceTarget.Text.Trim();
            Log("Đang lưu cấu hình giá cho: " + target + "...", Color.Yellow);

            var rates = new Dictionary<string, object>();
            rates["rateDePayout"] = ParseDouble(txtPriceDeReward.Text, 70);
            rates["rateDeComm"] = Math.Round(ParseDouble(txtPriceDeCost.Text, 0.72) * 100.0);
            rates["rateLoPayout"] = ParseDouble(txtPriceLoReward.Text, 80);
            rates["rateLoCost"] = Math.Round(ParseDouble(txtPriceLoCost.Text, 21.8) * 100.0);
            rates["rate3CPayout"] = ParseDouble(txtPrice3cReward.Text, 400);
            rates["rate3CComm"] = Math.Round(ParseDouble(txtPrice3cCost.Text, 0.70) * 100.0);
            rates["rateXien2Payout"] = ParseDouble(txtPriceXien2.Text, 10);
            rates["rateXien3Payout"] = ParseDouble(txtPriceXien3.Text, 40);
            rates["rateXien4Payout"] = ParseDouble(txtPriceXien4.Text, 100);

            ThreadPool.QueueUserWorkItem(delegate
            {
                if (target.StartsWith("[Thầu Chung") || string.IsNullOrEmpty(target))
                {
                    var pcfg = new Dictionary<string, object>();
                    pcfg["thau"] = rates;
                    pcfg["chuyen"] = rates;

                    var payload = new Dictionary<string, object>();
                    payload["price_config"] = pcfg;

                    var res = ApiClient.Post("/api/bot/config", payload);
                    SafeInvoke(delegate
                    {
                        Log("✓ Đã lưu bảng giá Thầu Chung thành công!", Color.LightGreen);
                        MessageBox.Show("Đã lưu bảng giá Thầu Chung thành công!", "Thành công", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    });
                }
                else
                {
                    var res = ApiClient.Post("/api/bot/client_prices", new { client_key = target, rates = rates });
                    SafeInvoke(delegate
                    {
                        if (res != null && res.ContainsKey("success") && Convert.ToBoolean(res["success"]))
                        {
                            Log("✓ Đã lưu giá riêng cho khách " + target + " thành công!", Color.LightGreen);
                            MessageBox.Show("Đã lưu bảng giá riêng cho " + target + " thành công!", "Thành công", MessageBoxButtons.OK, MessageBoxIcon.Information);
                            LoadConfig();
                        }
                        else
                        {
                            string err = res != null && res.ContainsKey("error") ? Convert.ToString(res["error"]) : "Lỗi lưu giá";
                            Log("Lưu giá thất bại: " + err, Color.OrangeRed);
                        }
                    });
                }
            });
        }

        private void DoDeleteCustomPrice()
        {
            string target = cboPriceTarget.Text.Trim();
            if (target.StartsWith("[Thầu Chung") || string.IsNullOrEmpty(target)) return;

            if (MessageBox.Show("Bạn có chắc chắn muốn xóa bảng giá riêng của " + target + "?\nKhách này sẽ quay về dùng bảng giá Thầu Chung.", "Xác nhận xóa", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
                return;

            Log("Đang xóa bảng giá riêng của " + target + "...", Color.Yellow);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Delete("/api/bot/client_prices", new { client_key = target });
                SafeInvoke(delegate
                {
                    Log("✓ Đã xóa bảng giá riêng của " + target + "! Khách sẽ dùng giá Thầu chung.", Color.LightGreen);
                    LoadConfig();
                });
            });
        }

        private void UpdateRuleCount()
        {
            string text = txtNumberLimitRules.Text;
            int count = 0;
            string[] lines = text.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            foreach (string l in lines)
            {
                string line = l.Trim();
                if (string.IsNullOrEmpty(line) || line.StartsWith("#")) continue;
                if (line.Contains("x") || line.Contains("=")) count++;
            }
            lblRuleCount.Text = string.Format("✓ Đã nhận diện {0} luật giới hạn số", count);
        }

        private void DoSaveConfig()
        {
            Log("Đang gửi toàn bộ cấu hình lên server...", Color.Yellow);

            var payload = new Dictionary<string, object>();
            payload["bot_token"] = txtBotToken.Text.Trim();
            payload["owner_chat_id"] = txtOwnerId.Text.Trim();
            payload["target_recipient"] = txtContractorId.Text.Trim();

            // Senders
            string[] rawSenders = txtAllowedSenders.Text.Split(new char[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries);
            List<string> senderList = new List<string>();
            foreach (string s in rawSenders)
            {
                string t = s.Trim();
                if (!string.IsNullOrEmpty(t)) senderList.Add(t);
            }
            payload["allowed_senders"] = senderList;
            payload["shareholders"] = shareholdersList;

            // Chế độ & Chuyển tiếp
            payload["mode"] = rdoModeInstant.Checked ? "instant" : "batch";
            payload["auto_reply_client"] = chkAutoReply.Checked;
            payload["auto_forward_excess"] = chkAutoForwardExcess.Checked;
            payload["check_recipient_ack"] = chkCheckRecipientAck.Checked;
            payload["forward_contractor_to_owner"] = chkForwardContractorToOwner.Checked;
            payload["forward_client_to_owner"] = chkForwardClientToOwner.Checked;

            payload["ok_detail_client"] = chkOkDetailClient.Checked;
            payload["ok_detail_contractor"] = chkOkDetailContractor.Checked;
            payload["cancel_detail_client"] = chkCancelDetailClient.Checked;
            payload["cancel_detail_contractor"] = chkCancelDetailContractor.Checked;

            payload["bet_filter_enabled"] = !string.IsNullOrEmpty(txtBetFilterKeywords.Text.Trim());
            payload["bet_filter_keywords"] = txtBetFilterKeywords.Text.Trim();

            // Giữ lại
            string rtype = "de_percent_lo_money";
            if (rdoRetainMoney.Checked) rtype = "money";
            else if (rdoRetainPercent.Checked) rtype = "percentage";
            else if (rdoRetainDeMoneyLoPct.Checked) rtype = "de_money_lo_percent";

            var rcfg = new Dictionary<string, object>();
            rcfg["retain_type"] = rtype;
            rcfg["type"] = rtype;
            rcfg["retain_de"] = ParseDouble(txtRetainDe.Text, 70);
            rcfg["retain_lo"] = ParseDouble(txtRetainLo.Text, 6);
            rcfg["retain_3c"] = ParseDouble(txtRetain3c.Text, 0);
            rcfg["retain_x"] = ParseDouble(txtRetainXien.Text, 0);
            rcfg["de"] = rcfg["retain_de"];
            rcfg["lo"] = rcfg["retain_lo"];
            rcfg["3c"] = rcfg["retain_3c"];
            rcfg["xien"] = rcfg["retain_x"];

            rcfg["retain_use_branch"] = chkRetainUseBranch.Checked;
            rcfg["branch_de"] = ParseDouble(txtBranchDe.Text, 17);
            rcfg["branch_lo"] = ParseDouble(txtBranchLo.Text, 0);
            rcfg["branch_3c"] = ParseDouble(txtBranch3c.Text, 0);
            rcfg["branch_x"] = ParseDouble(txtBranchXien.Text, 0);
            payload["retain_config"] = rcfg;

            // Giới hạn số
            payload["number_limit_enabled"] = chkNumberLimitEnabled.Checked;
            payload["number_limit_scope"] = rdoLimitGlobal.Checked ? "global" : "client";
            payload["number_limit_global"] = rdoLimitGlobal.Checked;
            payload["number_limit_client"] = rdoLimitClient.Checked;
            payload["number_limit_rules"] = txtNumberLimitRules.Text;
            var nlDefPayload = new Dictionary<string, object>();
            nlDefPayload["de"] = ParseDouble(txtLimitDefaultDe.Text, 0);
            nlDefPayload["lo"] = ParseDouble(txtLimitDefaultLo.Text, 0);
            nlDefPayload["bacang"] = ParseDouble(txtLimitDefault3c.Text, 0);
            nlDefPayload["xien"] = ParseDouble(txtLimitDefaultXien.Text, 0);
            payload["number_limit_defaults"] = nlDefPayload;

            // Khóa nhận cược
            var ccfg = new Dictionary<string, object>();
            ccfg["de_enabled"] = chkCutoffDe.Checked;
            ccfg["de_hour"] = (int)numCutoffDeH.Value;
            ccfg["de_minute"] = (int)numCutoffDeM.Value;
            ccfg["lo_enabled"] = chkCutoffLo.Checked;
            ccfg["lo_hour"] = (int)numCutoffLoH.Value;
            ccfg["lo_minute"] = (int)numCutoffLoM.Value;
            ccfg["admin_bypass"] = chkCutoffAdminBypass.Checked;
            payload["cutoff_config"] = ccfg;

            // Dọn dẹp
            payload["history_retention_hours"] = (double)numHistoryHours.Value;
            payload["cleanup_after_hours"] = (double)numTelegramCleanupHours.Value;

            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/config", payload);
                SafeInvoke(delegate
                {
                    if (res != null && res.ContainsKey("success") && Convert.ToBoolean(res["success"]))
                    {
                        Log("✓ LƯU CẤU HÌNH THÀNH CÔNG LÊN SERVER!", Color.LightGreen);
                        MessageBox.Show("Đã lưu toàn bộ cấu hình hệ thống lên Server thành công!", "Thành công", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    }
                    else
                    {
                        string err = res != null && res.ContainsKey("error") ? Convert.ToString(res["error"]) : "Lỗi không xác định!";
                        Log("Lưu cấu hình thất bại: " + err, Color.OrangeRed);
                    }
                });
            });
        }

        private void DoTestToken()
        {
            string token = txtBotToken.Text.Trim();
            if (string.IsNullOrEmpty(token))
            {
                MessageBox.Show("Vui lòng nhập Token Bot Telegram trước!", "Thông báo", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }
            Log("Đang kiểm tra Telegram Bot Token...", Color.Yellow);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/verify_token", new { token = token });
                SafeInvoke(delegate
                {
                    if (res != null && res.ContainsKey("success") && Convert.ToBoolean(res["success"]))
                    {
                        Log("✓ Token Telegram hợp lệ và hoạt động bình thường!", Color.LightGreen);
                        MessageBox.Show("Token Telegram chính xác và sẵn sàng hoạt động!", "Hợp lệ", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    }
                    else
                    {
                        Log("Token không phản hồi hoặc đã bị thu hồi!", Color.OrangeRed);
                    }
                });
            });
        }

        private void DoChangeAdminPassword()
        {
            string oldPwd = Microsoft.VisualBasic.Interaction.InputBox("Nhập Mật Khẩu Admin Hiện Tại:", "Đổi Mật Khẩu Quản Trị", "");
            if (string.IsNullOrEmpty(oldPwd)) return;

            string newPwd = Microsoft.VisualBasic.Interaction.InputBox("Nhập Mật Khẩu Mới (ít nhất 4 ký tự):", "Đổi Mật Khẩu Quản Trị", "");
            if (string.IsNullOrEmpty(newPwd)) return;

            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/change_password", new { old_password = oldPwd, new_password = newPwd });
                SafeInvoke(delegate
                {
                    if (res != null && res.ContainsKey("success") && Convert.ToBoolean(res["success"]))
                    {
                        ApiClient.AdminPassword = newPwd;
                        ThreadPool.QueueUserWorkItem(delegate { ApiClient.Login(newPwd); });
                        Log("✓ Đã đổi mật khẩu quản trị thành công!", Color.LightGreen);
                        MessageBox.Show("Đã đổi mật khẩu quản trị thành công!", "Thành công", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    }
                    else
                    {
                        string err = res != null && res.ContainsKey("error") ? Convert.ToString(res["error"]) : "Sai mật khẩu!";
                        MessageBox.Show("Lỗi đổi mật khẩu: " + err, "Thất bại", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    }
                });
            });
        }

        private void DoShowChatUsers()
        {
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Get("/api/bot/chats", 6000);
                SafeInvoke(delegate
                {
                    if (res != null && res.ContainsKey("users"))
                    {
                        var users = res["users"] as ArrayList;
                        if (users != null && users.Count > 0)
                        {
                            StringBuilder sb = new StringBuilder();
                            sb.AppendLine("DANH SÁCH NGƯỜI ĐÃ NHẮN TIN TỚI BOT:");
                            foreach (Dictionary<string, object> u in users)
                            {
                                string cid = u.ContainsKey("chat_id") ? Convert.ToString(u["chat_id"]) : "";
                                string uname = u.ContainsKey("username") ? Convert.ToString(u["username"]) : "";
                                string fname = u.ContainsKey("first_name") ? Convert.ToString(u["first_name"]) : "";
                                sb.AppendLine(string.Format("- ID: {0} | User: @{1} ({2})", cid, uname, fname));
                            }
                            MessageBox.Show(sb.ToString(), "Danh Sách Chat", MessageBoxButtons.OK, MessageBoxIcon.Information);
                            return;
                        }
                    }
                    MessageBox.Show("Chưa có danh sách chat hoặc bot chưa nhận tin.", "Thông báo", MessageBoxButtons.OK, MessageBoxIcon.Information);
                });
            });
        }

        private void DoTestContractor()
        {
            string target = txtContractorId.Text.Trim();
            if (string.IsNullOrEmpty(target))
            {
                MessageBox.Show("Vui lòng nhập ID Chủ thầu!", "Thông báo", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }

            Log("Đang gửi tin test tới Chủ thầu (" + target + ")...", Color.Yellow);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/test_message", new { target = target, message = "☆ Z8™ Bot Controller - Kiểm tra gửi thử chủ thầu thành công lúc " + DateTime.Now.ToString("HH:mm:ss") });
                SafeInvoke(delegate
                {
                    if (res != null && res.ContainsKey("success") && Convert.ToBoolean(res["success"]))
                    {
                        Log("✓ Đã gửi tin nhắn test tới Chủ thầu thành công!", Color.LightGreen);
                        MessageBox.Show("Đã gửi tin test tới Chủ thầu thành công!", "Thành công", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    }
                    else
                    {
                        string err = res != null && res.ContainsKey("error") ? Convert.ToString(res["error"]) : "Gửi thất bại!";
                        Log("Test gửi tin thất bại: " + err, Color.OrangeRed);
                        MessageBox.Show("Lỗi gửi tin: " + err, "Thất bại", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    }
                });
            });
        }

        private void DoCleanHistoryNow()
        {
            if (MessageBox.Show("Bạn có muốn dọn dẹp các tin nhắn cũ hơn " + numHistoryHours.Value + " giờ?", "Dọn dẹp lịch sử", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
                return;

            Log("Đang dọn dẹp lịch sử tin cược cũ...", Color.Yellow);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/cleanup_history", new { hours = (double)numHistoryHours.Value });
                SafeInvoke(delegate
                {
                    Log("✓ Đã dọn dẹp lịch sử tin nhắn cũ thành công!", Color.LightGreen);
                    LoadMessages();
                });
            });
        }

        private void DoBackupToTelegram()
        {
            Log("Đang nén dữ liệu và gửi bản sao lưu về Telegram...", Color.Teal);
            ThreadPool.QueueUserWorkItem(delegate
            {
                var res = ApiClient.Post("/api/bot/backup_telegram", new { });
                SafeInvoke(delegate
                {
                    if (res != null && res.ContainsKey("success") && Convert.ToBoolean(res["success"]))
                    {
                        string msg = res.ContainsKey("message") ? Convert.ToString(res["message"]) : "Đã gửi bản sao lưu về Telegram thành công!";
                        Log("✓ " + msg, Color.LightGreen);
                        MessageBox.Show(msg, "Sao Lưu Telegram", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    }
                    else
                    {
                        string err = res != null && res.ContainsKey("message") ? Convert.ToString(res["message"]) : "Lỗi gửi bản sao lưu!";
                        Log("✕ " + err, Color.OrangeRed);
                        MessageBox.Show(err, "Lỗi Sao Lưu", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    }
                });
            });
        }

        private void ExportListViewToCsv(ListView lv, string defaultFileName)
        {
            if (lv.Items.Count == 0)
            {
                MessageBox.Show("Không có dữ liệu trong danh sách để xuất!", "Thông báo", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }

            using (SaveFileDialog sfd = new SaveFileDialog())
            {
                sfd.Filter = "CSV files (*.csv)|*.csv|All files (*.*)|*.*";
                sfd.FileName = defaultFileName;
                if (sfd.ShowDialog() == DialogResult.OK)
                {
                    try
                    {
                        using (var sw = new StreamWriter(sfd.FileName, false, Encoding.UTF8))
                        {
                            sw.Write('\uFEFF'); // UTF-8 BOM cho Excel
                            List<string> headers = new List<string>();
                            foreach (ColumnHeader col in lv.Columns)
                            {
                                headers.Add("\"" + col.Text.Replace("\"", "\"\"") + "\"");
                            }
                            sw.WriteLine(string.Join(",", headers.ToArray()));

                            foreach (ListViewItem item in lv.Items)
                            {
                                List<string> row = new List<string>();
                                for (int i = 0; i < item.SubItems.Count; i++)
                                {
                                    row.Add("\"" + item.SubItems[i].Text.Replace("\"", "\"\"") + "\"");
                                }
                                sw.WriteLine(string.Join(",", row.ToArray()));
                            }
                        }
                        Log("✓ Đã xuất file Excel/CSV thành công: " + Path.GetFileName(sfd.FileName), Color.LightGreen);
                        MessageBox.Show("Đã xuất file thành công:\n" + sfd.FileName, "Xuất Excel/CSV Thành Công", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    }
                    catch (Exception ex)
                    {
                        Log("✕ Lỗi xuất file: " + ex.Message, Color.OrangeRed);
                        MessageBox.Show("Lỗi xuất file: " + ex.Message, "Lỗi", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    }
                }
            }
        }

        private string GetPrimaryLocalIp()
        {
            try
            {
                using (Socket socket = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, 0))
                {
                    socket.Connect("8.8.8.8", 65530);
                    IPEndPoint endPoint = socket.LocalEndPoint as IPEndPoint;
                    if (endPoint != null) return endPoint.Address.ToString();
                }
            }
            catch { }
            try
            {
                string hostName = Dns.GetHostName();
                foreach (IPAddress ip in Dns.GetHostAddresses(hostName))
                {
                    if (ip.AddressFamily == AddressFamily.InterNetwork && !IPAddress.IsLoopback(ip))
                    {
                        return ip.ToString();
                    }
                }
            }
            catch { }
            return "127.0.0.1";
        }

        private string GetSubnetPrefix(string ipStr)
        {
            if (string.IsNullOrEmpty(ipStr)) return "192.168.1.";
            int lastDot = ipStr.LastIndexOf('.');
            if (lastDot > 0) return ipStr.Substring(0, lastDot + 1);
            return "192.168.1.";
        }

        private void DoScanLanServer()
        {
            Log("🔍 Đang tự động quét mạng LAN để tìm Mi Box / Bot Server...", Color.Teal);
            string myIp = GetPrimaryLocalIp();
            string subnet = GetSubnetPrefix(myIp);
            if (lblMyIpInfo != null)
                lblMyIpInfo.Text = "IP máy: " + myIp + " (Đang quét...)";

            ThreadPool.QueueUserWorkItem(delegate
            {
                string foundUrl = null;

                // 1. Thử nhận gói tin phát sóng UDP Broadcast (Beacon) trên cổng 5006
                try
                {
                    using (UdpClient udp = new UdpClient())
                    {
                        udp.Client.SetSocketOption(SocketOptionLevel.Socket, SocketOptionName.ReuseAddress, true);
                        udp.Client.Bind(new IPEndPoint(IPAddress.Any, 5006));
                        udp.Client.ReceiveTimeout = 1200;
                        IPEndPoint remoteEp = new IPEndPoint(IPAddress.Any, 0);
                        byte[] bytes = udp.Receive(ref remoteEp);
                        if (bytes != null && bytes.Length > 0)
                        {
                            string json = Encoding.UTF8.GetString(bytes);
                            if (json.Contains("Z8_BOT_SERVER"))
                            {
                                foundUrl = "http://" + remoteEp.Address.ToString() + ":5005";
                            }
                        }
                    }
                }
                catch { }

                // 2. Quét song song dải subnet nếu chưa nhận được UDP Beacon
                if (string.IsNullOrEmpty(foundUrl))
                {
                    List<string> candidateIps = new List<string>();
                    for (int i = 1; i <= 254; i++)
                    {
                        candidateIps.Add(subnet + i);
                    }

                    int activeThreads = 0;
                    object lockObj = new object();
                    ManualResetEvent doneEvent = new ManualResetEvent(false);

                    foreach (string targetIp in candidateIps)
                    {
                        if (!string.IsNullOrEmpty(foundUrl)) break;

                        lock (lockObj) { activeThreads++; }
                        ThreadPool.QueueUserWorkItem(delegate(object state)
                        {
                            string ipToTest = (string)state;
                            try
                            {
                                if (string.IsNullOrEmpty(foundUrl))
                                {
                                    string testUrl = "http://" + ipToTest + ":5005/api/bot/status";
                                    var req = (HttpWebRequest)WebRequest.Create(testUrl);
                                    req.Timeout = 600;
                                    req.ReadWriteTimeout = 600;
                                    using (var resp = (HttpWebResponse)req.GetResponse())
                                    {
                                        if (resp.StatusCode == HttpStatusCode.OK)
                                        {
                                            lock (lockObj)
                                            {
                                                if (string.IsNullOrEmpty(foundUrl))
                                                {
                                                    foundUrl = "http://" + ipToTest + ":5005";
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                            catch { }
                            finally
                            {
                                lock (lockObj)
                                {
                                    activeThreads--;
                                    if (activeThreads <= 0 || !string.IsNullOrEmpty(foundUrl))
                                    {
                                        doneEvent.Set();
                                    }
                                }
                            }
                        }, targetIp);
                    }

                    doneEvent.WaitOne(3500);
                }

                // 3. Phản hồi và tự động kết nối
                SafeInvoke(delegate
                {
                    if (lblMyIpInfo != null)
                        lblMyIpInfo.Text = "IP máy: " + myIp + " (Dải " + subnet + "x)";

                    if (!string.IsNullOrEmpty(foundUrl))
                    {
                        txtBackendUrl.Text = foundUrl;
                        ApiClient.BaseUrl = foundUrl;
                        Log("✓ ĐÃ TỰ ĐỘNG TÌM THẤY VÀ KẾT NỐI: " + foundUrl, Color.LightGreen);
                        RefreshAll();
                        MessageBox.Show("🎉 ĐÃ TỰ ĐỘNG PHÁT HIỆN MÁY CHỦ BOT Z8!\n\n" +
                                        "👉 Địa chỉ: " + foundUrl + "\n" +
                                        "👉 Dải mạng phát hiện: " + subnet + "x\n\n" +
                                        "Đã tự động kết nối thành công, không cần nhập tay!",
                                        "Tự Động Nhận Diện Mạng LAN", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    }
                    else
                    {
                        Log("✕ Không phát hiện được máy chủ Bot trong dải " + subnet + "x", Color.Orange);
                        string manualIp = Microsoft.VisualBasic.Interaction.InputBox(
                            "Không tìm thấy máy chủ Bot tự động trong dải mạng " + subnet + "x.\n\n" +
                            "Hãy đảm bảo Mi Box/điện thoại và máy tính cùng kết nối WiFi!\n" +
                            "Hoặc nhập địa chỉ IP thủ công:",
                            "Nhập IP Máy Chủ LAN",
                            "http://" + subnet + "35:5005");

                        if (!string.IsNullOrEmpty(manualIp))
                        {
                            txtBackendUrl.Text = manualIp.Trim();
                            ApiClient.BaseUrl = manualIp.Trim();
                            RefreshAll();
                        }
                    }
                });
            });
        }

        private void UpdateShareholdersButtonLabel()
        {
            if (btnManageShareholders == null) return;
            double totalPct = 0;
            foreach (var s in shareholdersList)
            {
                if (s.ContainsKey("percent")) totalPct += Convert.ToDouble(s["percent"]);
            }
            btnManageShareholders.Text = string.Format("🤝 Cổ Đông ({0} ng - {1:0.#}%)", shareholdersList.Count, totalPct);
        }

        private void DoManageShareholders()
        {
            Form dlg = new Form
            {
                Text = "🤝 QUẢN LÝ CỔ ĐÔNG (ĂN CHIA PHẦN GIỮ LẠI)",
                Size = new Size(600, 420),
                StartPosition = FormStartPosition.CenterParent,
                FormBorderStyle = FormBorderStyle.FixedDialog,
                MaximizeBox = false,
                MinimizeBox = false,
                Font = new Font("Segoe UI", 9f)
            };

            Label lblInfo = new Label
            {
                Text = "Bot tự gửi các số giữ lại sau mỗi tin cho Cổ đông & tự chốt tiền thắng/thua cuối giờ theo %.",
                Location = new Point(15, 12),
                AutoSize = true,
                ForeColor = Color.FromArgb(71, 85, 105)
            };

            Label lblSummary = new Label
            {
                Text = "Cổ đông: 0% | Chủ bảng còn: 100%",
                Location = new Point(15, 34),
                AutoSize = true,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(5, 150, 105)
            };

            ListView lvSh = new ListView
            {
                Location = new Point(15, 60),
                Size = new Size(555, 220),
                View = View.Details,
                FullRowSelect = true,
                GridLines = true
            };
            lvSh.Columns.Add("Chat ID / @username", 210);
            lvSh.Columns.Add("Tên gợi nhớ", 200);
            lvSh.Columns.Add("Tỷ lệ (%)", 120);

            Action refreshList = delegate
            {
                lvSh.Items.Clear();
                double total = 0;
                foreach (var s in shareholdersList)
                {
                    string cid = s.ContainsKey("chat_id") ? Convert.ToString(s["chat_id"]) : "";
                    string nm = s.ContainsKey("name") ? Convert.ToString(s["name"]) : "";
                    double pct = s.ContainsKey("percent") ? Convert.ToDouble(s["percent"]) : 0;
                    total += pct;
                    var lvi = new ListViewItem(cid);
                    lvi.SubItems.Add(nm);
                    lvi.SubItems.Add(pct.ToString("0.##") + "%");
                    lvSh.Items.Add(lvi);
                }
                double rem = Math.Max(0, 100.0 - total);
                lblSummary.Text = string.Format("Tổng cổ đông: {0:0.##}% | Chủ bảng còn: {1:0.##}%", total, rem);
                lblSummary.ForeColor = total > 100 ? Color.Red : Color.FromArgb(5, 150, 105);
            };
            refreshList();

            Button btnAdd = new Button { Text = "➕ Thêm Cổ Đông", Location = new Point(15, 295), Size = new Size(140, 32), BackColor = Color.FromArgb(5, 150, 105), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Font = new Font("Segoe UI", 9f, FontStyle.Bold), Cursor = Cursors.Hand };
            btnAdd.FlatAppearance.BorderSize = 0;
            btnAdd.Click += delegate
            {
                string cid = Microsoft.VisualBasic.Interaction.InputBox("Nhập Chat ID hoặc @username Telegram của Cổ đông:", "Thêm Cổ Đông", "");
                if (string.IsNullOrWhiteSpace(cid)) return;
                string nm = Microsoft.VisualBasic.Interaction.InputBox("Nhập Tên gợi nhớ (tùy chọn):", "Thêm Cổ Đông", "");
                string pctStr = Microsoft.VisualBasic.Interaction.InputBox("Nhập tỷ lệ % ăn chia phần giữ lại (VD: 20, 30, 50):", "Thêm Cổ Đông", "20");
                double pct = ParseDouble(pctStr, 0);
                if (pct <= 0 || pct > 100)
                {
                    MessageBox.Show("Tỷ lệ % phải lớn hơn 0 và nhỏ hơn hoặc bằng 100!", "Lỗi", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return;
                }
                var entry = new Dictionary<string, object>();
                entry["chat_id"] = cid.Trim();
                entry["name"] = (nm ?? "").Trim();
                entry["percent"] = pct;
                shareholdersList.Add(entry);
                refreshList();
            };

            Button btnDel = new Button { Text = "🗑 Xóa Đã Chọn", Location = new Point(165, 295), Size = new Size(130, 32), BackColor = Color.FromArgb(220, 38, 38), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Font = new Font("Segoe UI", 9f, FontStyle.Bold), Cursor = Cursors.Hand };
            btnDel.FlatAppearance.BorderSize = 0;
            btnDel.Click += delegate
            {
                if (lvSh.SelectedIndices.Count > 0)
                {
                    int idx = lvSh.SelectedIndices[0];
                    if (idx >= 0 && idx < shareholdersList.Count)
                    {
                        shareholdersList.RemoveAt(idx);
                        refreshList();
                    }
                }
            };

            Button btnSaveDlg = new Button { Text = "💾 Lưu Lên Server", Location = new Point(420, 295), Size = new Size(150, 32), BackColor = Color.FromArgb(2, 132, 199), ForeColor = Color.White, FlatStyle = FlatStyle.Flat, Font = new Font("Segoe UI", 9f, FontStyle.Bold), Cursor = Cursors.Hand };
            btnSaveDlg.FlatAppearance.BorderSize = 0;
            btnSaveDlg.Click += delegate
            {
                double total = 0;
                foreach (var s in shareholdersList) total += Convert.ToDouble(s["percent"]);
                if (total > 100.001)
                {
                    MessageBox.Show("Tổng tỷ lệ % các cổ đông không được vượt quá 100%!", "Cảnh báo", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return;
                }
                UpdateShareholdersButtonLabel();
                DoSaveConfig();
                dlg.Close();
            };

            dlg.Controls.AddRange(new Control[] { lblInfo, lblSummary, lvSh, btnAdd, btnDel, btnSaveDlg });
            dlg.ShowDialog(this);
            UpdateShareholdersButtonLabel();
        }

        private double ParseDouble(string s, double defVal)
        {
            double v;
            if (double.TryParse(s, System.Globalization.NumberStyles.Any, System.Globalization.CultureInfo.InvariantCulture, out v))
                return v;
            return defVal;
        }
    }
}
