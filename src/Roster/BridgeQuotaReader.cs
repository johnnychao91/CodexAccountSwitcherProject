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

        internal static int PrintPrimary(bool includeBudget = false)
        {
            try
            {
                string storage = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CodexAccountSwitcher");
                var account = Account.Parse(Files.ReadAuth(Path.Combine(Installation.CodexHome, "auth.json")));
                using (var session = new UsageSession())
                {
                    var usage = session.ReadAsync(Installation.CliExe(), storage, account, CancellationToken.None).GetAwaiter().GetResult();
                    var availability = usage.GetAvailability(DateTimeOffset.UtcNow, TimeSpan.FromMinutes(1));
                    if (!includeBudget && availability == UsageAvailability.Unknown) return 1;
                    var windows = new System.Collections.Generic.Dictionary<string, double?>();
                    if (availability != UsageAvailability.Unknown)
                    {
                        if (usage.FiveHour != null) windows["five_hour"] = usage.FiveHour.RemainingPercent;
                        if (usage.Weekly != null) windows["weekly"] = usage.Weekly.RemainingPercent;
                    }
                    if (!includeBudget) Console.WriteLine(Json.Encode(windows));
                    else
                    {
                        var current = Account.Parse(Files.ReadAuth(Path.Combine(Installation.CodexHome, "auth.json")));
                        object sample = null;
                        var weekly = usage.Weekly;
                        if (current.Id == account.Id && usage.FetchedAt != default(DateTimeOffset) &&
                            usage.FetchedAt <= DateTimeOffset.UtcNow && DateTimeOffset.UtcNow - usage.FetchedAt <= TimeSpan.FromMinutes(1) &&
                            weekly != null && !weekly.InvalidPercentage &&
                            weekly.RemainingPercent.HasValue &&
                            !Double.IsNaN(weekly.RemainingPercent.Value) && !Double.IsInfinity(weekly.RemainingPercent.Value) &&
                            weekly.RemainingPercent.Value >= 0 && weekly.RemainingPercent.Value <= 100)
                            sample = new { remaining = weekly.RemainingPercent.Value,
                                reset_at = !weekly.ResetsAt.HasValue ? null : weekly.ResetsAt.Value.ToString("yyyy-MM-ddTHH:mm:sszzz", System.Globalization.CultureInfo.InvariantCulture), account_id = account.Id,
                                has_five_hour = usage.HasFiveHourWindow };
                        Console.WriteLine(Json.Encode(new { windows, sample }));
                    }
                    return 0;
                }
            }
            catch { return 1; }
        }

        internal static Task<QuotaCard[]> ReadAsync(CancellationToken token)
        {
            return Task.Run(() => Parse(Read("quota --overview", null, token)), token);
        }

        private static bool IsLogin(string command)
        {
            return Regex.IsMatch(command, @"\Aauth [a-zA-Z0-9][a-zA-Z0-9_-]{0,63} --provider (claude|antigravity)\z");
        }

        internal static Task<string> RoutingAsync(string command, string input, CancellationToken token)
        {
            if (!IsLogin(command) && command != "add-agent antigravity antigravity" && command != "add-agent claude claude" && command != "routing" && command != "save-routing" && command != "budget-status" && command != "budget-wake" && command != "budget-wake-rest" && command != "budget-ack" && command != "budget-allow" && command != "budget-reset" && command != "quota-resets" && command != "quota-reset") throw new ArgumentException("Invalid command");
            return Task.Run(() => Read(command, input, token), token);
        }

        private static string Read(string command, string input, CancellationToken token)
        {
            try
            {
                token.ThrowIfCancellationRequested();
                string exeDir = Path.GetDirectoryName(typeof(BridgeQuotaReader).Assembly.Location);
                DirectoryInfo releaseVersion = new DirectoryInfo(exeDir);
                DirectoryInfo release = releaseVersion.Parent;
                string root = exeDir;
                if (!File.Exists(Path.Combine(root, "bridge_cli.py")) &&
                    Regex.IsMatch(releaseVersion.Name, @"^v\d+\.\d+\.\d+$", RegexOptions.IgnoreCase) &&
                    release != null && String.Equals(release.Name, "release", StringComparison.OrdinalIgnoreCase) &&
                    release.Parent != null) root = release.Parent.FullName;
                string bridge = Path.Combine(root, "bridge_cli.py");
                string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
                if (String.IsNullOrEmpty(local)) local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                string pointer = Path.Combine(local, "CodexRoster", "bridge-python.txt");
                string python = File.Exists(pointer) ? File.ReadAllText(pointer, Encoding.UTF8).Trim() : "";
                if (!Regex.IsMatch(python, @"^[A-Za-z]:[\\/]") ||
                    !Regex.IsMatch(Path.GetFileName(python), @"^python(?:3(?:\.\d+)?)?\.exe$", RegexOptions.IgnoreCase) ||
                    !File.Exists(python)) python = Path.Combine(root, ".venv", "Scripts", "python.exe");
                if (!File.Exists(python) || !File.Exists(bridge) || !File.Exists(Path.Combine(root, "ai_bridge", "cli.py")))
                    return command == "quota --overview" ? Json.Encode(new[] { new { Name = "AI Bridge", Source = "設定", Note = "請執行 Setup-Roster.cmd 初始化或修復 AI Bridge。", Lines = new object[0] } }) : null;
                var start = new ProcessStartInfo(python, "-I \"" + bridge + "\" " + command) {
                    WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                    RedirectStandardInput = input != null, RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                if (IsLogin(command))
                {
                    // Let the official login own its terminal and browser flow.
                    start.CreateNoWindow = false;
                    start.RedirectStandardInput = start.RedirectStandardOutput = start.RedirectStandardError = false;
                    start.StandardOutputEncoding = start.StandardErrorEncoding = null;
                    using (var login = Process.Start(start))
                    {
                        if (login == null) return null;
                        login.WaitForExit();
                        return login.ExitCode == 0 ? "ok" : null;
                    }
                }
                using (var process = new Process { StartInfo = start })
                {
                    if (!process.Start()) return null;
                    Task<string> output = Task.Run(() => ReadBounded(process.StandardOutput));
                    Task<string> errors = Task.Run(() => ReadBounded(process.StandardError));
                    using (var registration = token.Register(() => Kill(process)))
                    {
                        if (input != null)
                        {
                            var bytes = Encoding.UTF8.GetBytes(input);
                            using (var stream = process.StandardInput.BaseStream) stream.Write(bytes, 0, bytes.Length);
                        }
                        if (!process.WaitForExit(45000)) { Kill(process); return null; }
                        token.ThrowIfCancellationRequested();
                        if (!Task.WaitAll(new Task[] { output, errors }, 2000) || process.ExitCode != 0 || output.Result == null) return null;
                        return output.Result;
                    }
                }
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception) { return null; }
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
