// The double-click entry of the player: runs tools\start_app.ps1 (the same flow as Start-AI.cmd)
// without a console window, and shows what went wrong in a message box when it fails.
// Built by tools\launcher\build.ps1 into "AI 說故事.exe" at the project root.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("AI 說故事")]
[assembly: AssemblyProduct("AI 說故事")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Launcher
{
    const string Title = "AI 說故事";

    [STAThread]
    static int Main()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(root, "tools", "start_app.ps1");
        if (!File.Exists(script))
        {
            Fail("找不到 tools\\start_app.ps1。\n這個啟動器要放在專案資料夾的最上層。");
            return 1;
        }
        var info = new ProcessStartInfo
        {
            FileName = "powershell.exe",
            Arguments = "-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\"",
            WorkingDirectory = root,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        var errors = new StringBuilder();
        try
        {
            using (var process = Process.Start(info))
            {
                // Read both streams as they come so a long first-time build cannot fill a pipe and hang.
                process.OutputDataReceived += delegate { };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                {
                    if (e.Data != null) errors.AppendLine(e.Data);
                };
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                // The server the script starts inherits these pipes and keeps them open for as long as
                // it runs, so wait for the script alone: WaitForExit() without a timeout would also
                // wait for the pipes to close.
                while (!process.WaitForExit(500)) { }
                if (process.ExitCode == 0) return 0;
                System.Threading.Thread.Sleep(300);  // let the last error lines arrive
            }
        }
        catch (Exception e)
        {
            errors.AppendLine(e.Message);
        }
        string detail = errors.ToString().Trim();
        if (detail.Length > 1200) detail = detail.Substring(0, 1200) + "…";
        Fail("播放器沒有啟動。\n\n" + detail + "\n\n伺服器的記錄在 app\\server\\server-error.log。");
        return 1;
    }

    static void Fail(string message)
    {
        MessageBox.Show(message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
    }
}
