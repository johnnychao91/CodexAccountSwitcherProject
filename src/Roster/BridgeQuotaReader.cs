using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace CodexAccountSwitcher
{
    internal static class BridgeQuotaReader
    {
        private const int OutputLimit = 131072;

        private static QuotaCard[] Unavailable()
        {
            return new[] { new QuotaCard { Name = "AI Bridge", Source = "本機", Note = "目前無法讀取額度資訊。", Lines = new QuotaLine[0] } };
        }

        internal static QuotaCard[] Parse(string text)
        {
            try
            {
                if (String.IsNullOrEmpty(text) || text.Length > OutputLimit) return Unavailable();
                QuotaCard[] cards = Json.Decode<QuotaCard[]>(text);
                if (cards == null || cards.Length > 64) return Unavailable();
                foreach (QuotaCard card in cards)
                {
                    if (card == null || !Valid(card.Name, 200, false) || !Valid(card.Source, 200, false) ||
                        !Valid(card.Note, 1000, true) || card.Lines == null || card.Lines.Length > 32) return Unavailable();
                    foreach (QuotaLine line in card.Lines)
                    {
                        if (line == null || !Valid(line.Label, 200, false) || !Valid(line.Reset, 300, true) ||
                            (line.Remaining.HasValue && (Double.IsNaN(line.Remaining.Value) || Double.IsInfinity(line.Remaining.Value) || line.Remaining.Value < 0 || line.Remaining.Value > 100))) return Unavailable();
                    }
                }
                return cards;
            }
            catch (Exception) { return Unavailable(); }
        }

        private static bool Valid(string value, int max, bool optional)
        {
            return value == null ? optional : value.Length <= max && (optional || !String.IsNullOrWhiteSpace(value));
        }

        internal static Task<QuotaCard[]> ReadAsync(CancellationToken token)
        {
            return Task.Run(() => Read(token), token);
        }

        private static QuotaCard[] Read(CancellationToken token)
        {
            try
            {
                token.ThrowIfCancellationRequested();
                string exeDir = Path.GetDirectoryName(typeof(BridgeQuotaReader).Assembly.Location);
                DirectoryInfo releaseVersion = new DirectoryInfo(exeDir);
                DirectoryInfo release = releaseVersion.Parent;
                if (!Regex.IsMatch(releaseVersion.Name, @"^v\d+\.\d+\.\d+$", RegexOptions.IgnoreCase) || release == null ||
                    !String.Equals(release.Name, "release", StringComparison.OrdinalIgnoreCase) || release.Parent == null) return Unavailable();
                string root = release.Parent.FullName;
                string python = Path.Combine(root, ".venv", "Scripts", "python.exe");
                string bridge = Path.Combine(root, "bridge_cli.py");
                if (!File.Exists(python) || !File.Exists(bridge))
                    return new[] { new QuotaCard { Name = "AI Bridge", Source = "本機", Note = "尚未安裝本機 AI Bridge，請依專案指南建立 Python 環境。", Lines = new QuotaLine[0] } };
                var start = new ProcessStartInfo(python, "-I \"" + bridge + "\" quota") {
                    WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                    RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                using (var process = new Process { StartInfo = start })
                {
                    if (!process.Start()) return Unavailable();
                    Task<string> output = Task.Run(() => ReadBounded(process.StandardOutput));
                    Task<string> errors = Task.Run(() => ReadBounded(process.StandardError));
                    using (var registration = token.Register(() => Kill(process)))
                    {
                        if (!process.WaitForExit(40000)) { Kill(process); return Unavailable(); }
                        token.ThrowIfCancellationRequested();
                        if (!Task.WaitAll(new Task[] { output, errors }, 2000) || process.ExitCode != 0 || output.Result == null) return Unavailable();
                        return Parse(output.Result);
                    }
                }
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception) { return Unavailable(); }
        }

        private static string ReadBounded(StreamReader reader)
        {
            var builder = new StringBuilder();
            var buffer = new char[4096];
            bool exceeded = false;
            int count;
            while ((count = reader.Read(buffer, 0, buffer.Length)) > 0)
            {
                if (builder.Length + count <= OutputLimit) builder.Append(buffer, 0, count);
                else exceeded = true;
            }
            return exceeded ? null : builder.ToString();
        }

        private static void Kill(Process process)
        {
            try { if (!process.HasExited) process.Kill(); }
            catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { }
        }
    }
}
