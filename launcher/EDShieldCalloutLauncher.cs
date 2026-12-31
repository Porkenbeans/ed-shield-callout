// ED Shield Callout 2 — Copyright (C) 2026 Porkenbeans.
// SPDX-License-Identifier: GPL-3.0-or-later; additional terms: see NOTICE.
// https://github.com/Porkenbeans/ed-shield-callout
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;

[assembly: AssemblyTitle("ED Shield Callout")]
[assembly: AssemblyVersion("2.1.0.0")]
[assembly: AssemblyFileVersion("2.1.0.0")]
[assembly: AssemblyInformationalVersion("2.1.0")]

static class ShieldCalloutLauncher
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

    static string Python(string root)
    {
        string configured = Environment.GetEnvironmentVariable("ED_SHIELD_PYTHON");
        if (!String.IsNullOrWhiteSpace(configured))
        {
            configured = configured.Trim().Trim('"');
            if (File.Exists(configured)) return configured;
            if (File.Exists(Path.Combine(configured,"pythonw.exe"))) return Path.Combine(configured,"pythonw.exe");
        }
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        foreach (string candidate in new [] {
            Path.Combine(root,".venv","Scripts","pythonw.exe"),
            Path.Combine(root,"python","pythonw.exe"),
            Path.Combine(local,"Programs","Python","Python312","pythonw.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Python312","pythonw.exe"),
            @"C:\Python312\pythonw.exe" })
            if (File.Exists(candidate)) return candidate;
        var search = new ProcessStartInfo("py.exe", "-3.12 -c \"import sys;print(sys.executable)\"");
        search.UseShellExecute = false; search.CreateNoWindow = true;
        search.RedirectStandardOutput = true; search.RedirectStandardError = true;
        try {
            using (Process process = Process.Start(search)) {
                if (!process.WaitForExit(5000)) { process.Kill(); return null; }
                string path = process.StandardOutput.ReadToEnd().Trim();
                string windowless = Path.Combine(Path.GetDirectoryName(path), "pythonw.exe");
                if (process.ExitCode == 0 && File.Exists(windowless)) return windowless;
            }
        } catch (Exception) { }
        return null;
    }

    [STAThread]
    static int Main(string[] args)
    {
        try {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string script = Path.Combine(root,"app.py");
            if (!File.Exists(script)) throw new FileNotFoundException("Extract the complete ED-Shield-Callout folder first. Keep this EXE with app.py and web/.");
            string python = Python(root);
            if (python == null) throw new FileNotFoundException("Python 3.12 (64-bit) was not found. Install it from python.org, or set ED_SHIELD_PYTHON to its folder. WebView2 is also required.");
            var arguments = new StringBuilder(Quote(script));
            foreach (string arg in args) arguments.Append(" ").Append(Quote(arg));
            var start = new ProcessStartInfo(python, arguments.ToString());
            start.WorkingDirectory = root; start.UseShellExecute = false; start.CreateNoWindow = true;
            start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            Process.Start(start);
            return 0;
        } catch (Exception error) {
            MessageBoxW(IntPtr.Zero,error.Message,"ED Shield Callout",0x10);
            return 1;
        }
    }
}
