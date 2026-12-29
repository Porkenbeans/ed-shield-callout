// ED Shield Callout - Copyright (C) 2026 Porkenbeans
// SPDX-License-Identifier: GPL-3.0-or-later (additional terms: see NOTICE)
// https://github.com/Porkenbeans/ed-shield-callout
//
// ED Shield Callout launcher - a tiny Windows GUI (WinExe) stub with no console window.
//
//   ED-Shield-Callout.exe                 starts live mode under pythonw.exe (silent, tray icon)
//   ED-Shield-Callout.exe --pick-voice    runs a console mode (voice picker, --test-tts, ...)
//
// Python 3.12 is located via ED_SHIELD_PYTHON, the standard installer folder, or the
// "py -3.12" launcher. Build with launcher\build_launcher.bat (csc.exe from .NET Framework 4).

using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

static class Launcher
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    private const uint MB_ICONERROR = 0x10;
    private const uint MB_SETFOREGROUND = 0x10000;

    private const string AppName = "ED Shield Callout";

    // CLI modes that need a console window (output / keyboard input).
    private static readonly string[] ConsoleFlags = new string[]
    {
        "--pick-voice", "--list-voices", "--test-tts", "--diagnose", "--once",
        "--simulate", "--simulate-hull", "--hud-preview", "--move-hud", "--help", "-h", "--version",
    };

    // Quick CLI modes where the console should stay open until Enter is pressed.
    private static readonly string[] HoldFlags = new string[]
    {
        "--pick-voice", "--list-voices", "--test-tts", "--move-hud",
    };

    private static int Main(string[] args)
    {
        string exePath = Process.GetCurrentProcess().MainModule.FileName;
        string appDir = Path.GetDirectoryName(exePath);
        string script = Path.Combine(appDir, "ed_shield_callout.py");

        if (!File.Exists(script))
        {
            Error(appDir,
                "ed_shield_callout.py was not found next to ED-Shield-Callout.exe.\n\n" +
                "Keep the whole ED-Shield-Callout folder together. If you ran the exe " +
                "straight from a zip, extract the full folder first and start it again.");
            return 2;
        }

        string tempRoot = Path.GetFullPath(Path.GetTempPath()).TrimEnd('\\');
        string fullDir = Path.GetFullPath(appDir).TrimEnd('\\');
        if (fullDir.StartsWith(tempRoot + "\\", StringComparison.OrdinalIgnoreCase))
        {
            Error(appDir,
                "It looks like ED-Shield-Callout.exe was started from inside a zip archive.\n\n" +
                "Extract the whole ED-Shield-Callout folder first, then run " +
                "ED-Shield-Callout.exe from the extracted folder.");
            return 2;
        }

        bool consoleMode = false;
        bool hold = false;
        foreach (string arg in args)
        {
            if (MatchesFlag(arg, ConsoleFlags)) consoleMode = true;
            if (MatchesFlag(arg, HoldFlags)) hold = true;
        }

        string python = FindPython("python.exe");
        if (python == null)
        {
            Error(appDir, MissingPythonMessage);
            return 2;
        }
        string pythonw = SiblingPythonw(python);

        var psi = new ProcessStartInfo();
        psi.WorkingDirectory = appDir;
        psi.UseShellExecute = false;

        if (consoleMode)
        {
            psi.FileName = python;
            psi.Arguments = BuildArguments(script, args);
            psi.CreateNoWindow = false;  // the console child gets its own console window
            if (hold) psi.EnvironmentVariables["ED_SHIELD_CONSOLE_HOLD"] = "1";
            try
            {
                using (Process p = Process.Start(psi))
                {
                    p.WaitForExit();
                    return p.ExitCode;
                }
            }
            catch (Exception exc)
            {
                Error(appDir, "Could not start Python:\n" + exc.Message);
                return 1;
            }
        }

        // Live mode: no console window, runs in the background with a tray icon.
        psi.FileName = pythonw ?? python;
        psi.Arguments = BuildArguments(script, args);
        psi.CreateNoWindow = true;
        try
        {
            Process.Start(psi);
        }
        catch (Exception exc)
        {
            Error(appDir, "Could not start Python:\n" + exc.Message);
            return 1;
        }
        return 0;
    }

    private const string MissingPythonMessage =
        "Python 3.12 (64-bit) was not found.\n\n" +
        "Install Python 3.12 from https://www.python.org/downloads/ " +
        "(tick \"Add python.exe to PATH\"), then run ED-Shield-Callout.exe again.\n\n" +
        "If Python 3.12 is installed somewhere non-standard, set the ED_SHIELD_PYTHON " +
        "environment variable to its folder (or python.exe path).";

    private static bool MatchesFlag(string arg, string[] flags)
    {
        foreach (string flag in flags)
        {
            if (arg.Equals(flag, StringComparison.OrdinalIgnoreCase)) return true;
            if (arg.StartsWith(flag + "=", StringComparison.OrdinalIgnoreCase)) return true;
        }
        return false;
    }

    private static bool IsFile(string path)
    {
        try { return !string.IsNullOrEmpty(path) && File.Exists(path); }
        catch (Exception) { return false; }
    }

    private static string FindPython(string exeName)
    {
        // 1. Explicit override: ED_SHIELD_PYTHON = python.exe path or folder.
        string env = Environment.GetEnvironmentVariable("ED_SHIELD_PYTHON");
        if (!string.IsNullOrEmpty(env))
        {
            env = env.Trim().Trim('"');
            if (IsFile(env)) return env;
            string inDir = Path.Combine(env, "python.exe");
            if (IsFile(inDir)) return inDir;
        }

        // 2. Standard per-user / machine-wide 3.12 install locations.
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string[] fixedCandidates = new string[]
        {
            Path.Combine(local, "Programs", "Python", "Python312", "python.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Python312", "python.exe"),
            @"C:\Python312\python.exe",
        };
        foreach (string candidate in fixedCandidates)
        {
            if (IsFile(candidate)) return candidate;
        }

        // 3. The "py -3.12" launcher (covers custom install folders).
        string windir = Environment.GetEnvironmentVariable("WINDIR") ?? @"C:\Windows";
        string py = Path.Combine(windir, "py.exe");
        if (IsFile(py))
        {
            try
            {
                var psi = new ProcessStartInfo(py, "-3.12 -c \"import sys;print(sys.executable)\"");
                psi.UseShellExecute = false;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.CreateNoWindow = true;
                using (Process p = Process.Start(psi))
                {
                    string stdout = p.StandardOutput.ReadToEnd().Trim();
                    p.WaitForExit(5000);
                    if (p.ExitCode == 0 && IsFile(stdout)) return stdout;
                }
            }
            catch (Exception) { }
        }
        return null;
    }

    private static string SiblingPythonw(string pythonExe)
    {
        try
        {
            string pythonw = Path.Combine(Path.GetDirectoryName(pythonExe), "pythonw.exe");
            if (IsFile(pythonw)) return pythonw;
        }
        catch (Exception) { }
        return null;
    }

    private static string BuildArguments(string script, string[] args)
    {
        var sb = new StringBuilder();
        sb.Append(Quote(script));
        foreach (string arg in args)
        {
            sb.Append(' ');
            sb.Append(Quote(arg));
        }
        return sb.ToString();
    }

    // Quote one argument following the CommandLineToArgvW / MSVCRT rules.
    private static string Quote(string arg)
    {
        if (arg == null) arg = "";
        if (arg.Length == 0) return "\"\"";
        bool needsQuotes = false;
        foreach (char c in arg)
        {
            if (c == ' ' || c == '\t' || c == '"' || c == '\n' || c == '\v') { needsQuotes = true; break; }
        }
        if (!needsQuotes) return arg;
        var sb = new StringBuilder();
        sb.Append('"');
        int backslashes = 0;
        foreach (char c in arg)
        {
            if (c == '\\')
            {
                backslashes++;
            }
            else if (c == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
            }
            else
            {
                if (backslashes > 0) { sb.Append('\\', backslashes); backslashes = 0; }
                sb.Append(c);
            }
        }
        if (backslashes > 0) sb.Append('\\', backslashes * 2);
        sb.Append('"');
        return sb.ToString();
    }

    private static void Error(string appDir, string text)
    {
        string log = Path.Combine(appDir ?? "", "ed_shield_callout_launcher.log");
        try { File.AppendAllText(log, DateTime.Now.ToString("s") + " " + text.Replace("\n", " ") + "\r\n"); }
        catch (Exception) { }
        MessageBoxW(IntPtr.Zero, text, AppName, MB_ICONERROR | MB_SETFOREGROUND);
    }
}
