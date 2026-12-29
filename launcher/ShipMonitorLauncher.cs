// ED Ship Monitor — independent companion. Copyright (C) 2026 Porkenbeans.
// SPDX-License-Identifier: GPL-3.0-or-later (additional terms: see NOTICE)
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

static class ShipMonitorLauncher
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr h, string text, string title, uint type);

    static string Quote(string argument)
    {
        var result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in argument)
        {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') { result.Append('\\', slashes * 2 + 1); result.Append('"'); }
            else { result.Append('\\', slashes); result.Append(c); }
            slashes = 0;
        }
        result.Append('\\', slashes * 2);
        result.Append('"');
        return result.ToString();
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string python = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
            string script = Path.Combine(root, "app.py");
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("The companion's files are incomplete. Run setup.bat in the ED Ship Monitor folder first.\n\nDo not move this EXE out of its folder; create a shortcut instead.");
            var arguments = new StringBuilder(Quote(script));
            foreach (string arg in args) arguments.Append(" ").Append(Quote(arg));
            var start = new ProcessStartInfo(python, arguments.ToString());
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            Process.Start(start);
            return 0;
        }
        catch (Exception error)
        {
            MessageBoxW(IntPtr.Zero, error.Message + "\n\nYour original ED Shield Callout has not been changed.", "ED Ship Monitor", 0x10);
            return 1;
        }
    }
}
