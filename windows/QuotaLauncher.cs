using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class QuotaLauncher
{
    [STAThread]
    private static void Main()
    {
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            Process.Start(new ProcessStartInfo {
                FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                                        @"anaconda3\pythonw.exe"),
                Arguments = "\"" + Path.Combine(folder, "app.py") + "\"",
                WorkingDirectory = folder,
                UseShellExecute = false,
                CreateNoWindow = true
            });
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Codex 额度");
        }
    }
}
