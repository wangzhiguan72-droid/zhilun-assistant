using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class DesktopHost : Form
{
    private readonly WebView2 view = new WebView2();
    private readonly Label loading = new Label();
    private readonly Uri home;
    private readonly string token;
    private readonly bool smoke;
    private bool ready;
    private int exitCode = 1;

    private DesktopHost(Uri target, string secret, string profile, bool smokeMode)
    {
        home = target;
        token = secret;
        smoke = smokeMode;
        Text = Environment.GetEnvironmentVariable("ZL_WINDOW_TITLE") ?? "智论助手";
        var bounds = Screen.FromPoint(Cursor.Position).WorkingArea;
        MinimumSize = new Size(Math.Min(810, bounds.Width), Math.Min(560, bounds.Height));
        float scale;
        using (var graphics = CreateGraphics()) scale = graphics.DpiX / 96f;
        Size = new Size(Math.Min((int)(1280 * scale), bounds.Width), Math.Min((int)(820 * scale), bounds.Height));
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        var menu = new MenuStrip();
        var file = new ToolStripMenuItem("文件(&F)");
        file.DropDownItems.Add(new ToolStripMenuItem("打开文件…", null, (s,e) => Command("open"), Keys.Control | Keys.O));
        file.DropDownItems.Add(new ToolStripMenuItem("退出", null, (s,e) => Close(), Keys.Alt | Keys.F4));
        var work = new ToolStripMenuItem("工作区(&W)");
        work.DropDownItems.Add(new ToolStripMenuItem("数据分析", null, (s,e) => Command("data"), Keys.Control | Keys.D1));
        work.DropDownItems.Add(new ToolStripMenuItem("论文核查", null, (s,e) => Command("paper"), Keys.Control | Keys.D2));
        work.DropDownItems.Add(new ToolStripMenuItem("写作副驾", null, (s,e) => Command("copilot"), Keys.Control | Keys.D3));
        var display = new ToolStripMenuItem("视图(&V)");
        display.DropDownItems.Add(new ToolStripMenuItem("放大", null, (s,e) => Zoom(0.1), Keys.Control | Keys.Oemplus));
        display.DropDownItems.Add(new ToolStripMenuItem("缩小", null, (s,e) => Zoom(-0.1), Keys.Control | Keys.OemMinus));
        display.DropDownItems.Add(new ToolStripMenuItem("重置缩放", null, (s,e) => view.ZoomFactor = 1, Keys.Control | Keys.D0));
        var help = new ToolStripMenuItem("帮助(&H)");
        help.DropDownItems.Add(new ToolStripMenuItem("使用帮助", null, (s,e) => Command("help"), Keys.F1));
        menu.Items.AddRange(new ToolStripItem[] {file, work, display, help});
        MainMenuStrip = menu;
        Controls.Add(menu);
        loading.Text = "智论助手正在准备工作区…";
        loading.TextAlign = ContentAlignment.MiddleCenter;
        loading.Font = new Font("Microsoft YaHei UI", 14);
        loading.Dock = DockStyle.Fill;
        loading.BackColor = Color.FromArgb(247, 249, 252);
        Controls.Add(loading);
        view.Dock = DockStyle.Fill;
        view.Visible = false;
        Controls.Add(view);
        view.BringToFront();
        Shown += async (s,e) => await StartAsync(profile);
        FormClosing += (s,e) =>
        {
            if (!smoke && ready && e.CloseReason == CloseReason.UserClosing)
                e.Cancel = MessageBox.Show(this, "关闭后将清除本窗口的文件、分析结果和临时模型设置。请先导出需要保留的报告。", "关闭工作区？",
                    MessageBoxButtons.OKCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.OK;
            if (!smoke && !ready) exitCode = 0;
        };
        FormClosed += (s,e) => { view.Dispose(); Environment.ExitCode = exitCode; };
    }

    private bool SameOrigin(Uri uri)
    {
        return uri != null && uri.IsAbsoluteUri && uri.Scheme == "http"
            && uri.Host == "127.0.0.1" && uri.Port == home.Port;
    }

    private async Task StartAsync(string profile)
    {
        try
        {
            Directory.CreateDirectory(profile);
            var environment = await CoreWebView2Environment.CreateAsync(null, profile);
            await view.EnsureCoreWebView2Async(environment);
            using (var graphics = CreateGraphics())
                view.ZoomFactor = Math.Max(0.75, Math.Min(1, ClientSize.Width * 96.0 / graphics.DpiX / 1160));
            var core = view.CoreWebView2;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.IsWebMessageEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.AreBrowserAcceleratorKeysEnabled = false;
            core.AddWebResourceRequestedFilter("http://127.0.0.1:" + home.Port + "/*",
                CoreWebView2WebResourceContext.All);
            core.WebResourceRequested += (s,e) =>
            {
                Uri uri;
                if (Uri.TryCreate(e.Request.Uri, UriKind.Absolute, out uri) && SameOrigin(uri))
                    e.Request.Headers.SetHeader("X-Zhilun-Desktop", token);
            };
            core.NavigationStarting += (s,e) =>
            {
                Uri uri;
                if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out uri) || !SameOrigin(uri))
                {
                    e.Cancel = true;
                    OpenExternal(uri);
                }
            };
            core.NewWindowRequested += (s,e) =>
            {
                e.Handled = true;
                Uri uri;
                if (Uri.TryCreate(e.Uri, UriKind.Absolute, out uri))
                {
                    // A reviewer must not replace the active editor and lose its state.
                    if (SameOrigin(uri) && !uri.AbsolutePath.StartsWith("/s/", StringComparison.Ordinal))
                        view.CoreWebView2.Navigate(uri.ToString());
                    else OpenExternal(uri);
                }
            };
            core.DownloadStarting += async (s,e) =>
            {
                using (var pending = e.GetDeferral())
                {
                await Task.Yield();
                using (var dialog = new SaveFileDialog())
                {
                    dialog.FileName = Path.GetFileName(e.ResultFilePath);
                    if (dialog.ShowDialog(this) == DialogResult.OK)
                    {
                        e.ResultFilePath = dialog.FileName;
                        e.Handled = true;
                    }
                    else e.Cancel = true;
                }
                }
            };
            core.NavigationCompleted += async (s,e) =>
            {
                if (!e.IsSuccess) { if (!ready) Fail("工作区加载失败：" + e.WebErrorStatus); return; }
                try {
                string result = await core.ExecuteScriptAsync(
                    "Boolean(document.body && document.body.innerText.length > 100 && typeof window.zlDesktopCommand === 'function')");
                ready = result == "true";
                if (smoke && !ready) { Fail("工作区未就绪"); return; }
                loading.Visible = false;
                view.Visible = true;
                var capture = Environment.GetEnvironmentVariable("ZL_WINDOW_CAPTURE");
                if (smoke) {
                    var status = await core.ExecuteScriptAsync(
                        "['paper','copilot','data'].every((c,i)=>window.zlDesktopCommand(c) && " +
                        "document.getElementById('tab-'+['check','copilot','analyze'][i]).offsetWidth>0) && " +
                        "document.querySelector('.desktop-nav').offsetWidth>0");
                    if (status != "true") { Fail("工作区导航异常"); return; }
                    if (home.Query == "?localfile=1") {
                        for (int attempt = 0; attempt < 200; attempt++) {
                            status = await core.ExecuteScriptAsync(
                                "Boolean(state.fileId && state.rows > 0 && window._lastDatacheckMarkdown)");
                            if (status == "true") break;
                            await Task.Delay(100);
                        }
                        if (status != "true") { Fail("数据文件导入或体检失败"); return; }
                    }
                }
                if (smoke && !string.IsNullOrEmpty(capture))
                {
                    await Task.Delay(350);
                    using (var output = File.Create(capture))
                        await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, output);
                }
                exitCode = 0;
                if (smoke) Close();
                } catch (Exception ex) { if (!IsDisposed) Fail(ex.Message); }
            };
            core.Navigate(home.ToString());
        }
        catch (Exception ex) { Fail("无法启动桌面窗口：" + ex.Message); }
    }

    private void Fail(string message)
    {
        if (smoke) { Console.Error.WriteLine(message); Close(); }
        else loading.Text = message;
    }

    private void OpenExternal(Uri uri)
    {
        if (uri != null && (uri.Scheme == "https" || uri.Scheme == "http"))
            Process.Start(new ProcessStartInfo(uri.ToString()) { UseShellExecute = true });
    }

    private async void Command(string command)
    {
        if (!ready) return;
        await view.CoreWebView2.ExecuteScriptAsync("window.zlDesktopCommand('" + command + "')");
    }

    private void Zoom(double delta)
    {
        if (ready) view.ZoomFactor = Math.Max(0.7, Math.Min(1.5, view.ZoomFactor + delta));
    }

    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();

    [STAThread]
    private static int Main()
    {
        Uri target;
        var url = Environment.GetEnvironmentVariable("ZL_WINDOW_URL");
        var secret = Environment.GetEnvironmentVariable("ZL_WINDOW_TOKEN");
        var profile = Environment.GetEnvironmentVariable("ZL_WINDOW_PROFILE");
        if (!Uri.TryCreate(url, UriKind.Absolute, out target) || target.Scheme != "http"
            || target.Host != "127.0.0.1" || target.Port < 1024
            || (target.AbsolutePath != "/" || (target.Query != "" && target.Query != "?localfile=1"))
            || string.IsNullOrWhiteSpace(secret) || secret.Length < 32
            || string.IsNullOrWhiteSpace(profile)) return 2;
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new DesktopHost(target, secret, profile,
            Environment.GetEnvironmentVariable("ZL_WINDOW_SMOKE") == "1"));
        return Environment.ExitCode;
    }
}
