using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;

namespace CodexAccountSwitcher
{
    public sealed class QuotaLine
    {
        public bool Disabled { get; set; }
        internal bool Stale;
        internal QuotaLine AsStale()
        {
            var copy = (QuotaLine)MemberwiseClone();
            copy.Stale = true;
            return copy;
        }
        public string Label { get; set; }
        public string Owner { get; set; }
        public string Pool { get; set; }
        public string Window { get; set; }
        public string Agent { get; set; }
        public string ReportedReset { get; set; }
        internal string Title;
        internal DateTimeOffset? Manual;
        public bool Editable { get { return !Disabled && !String.IsNullOrEmpty(Owner) && !String.IsNullOrEmpty(Pool) && !String.IsNullOrEmpty(Window); } }
        public string Reset { get; set; }
        public double? Remaining { get; set; }
        public bool Known { get { return Remaining.HasValue && Remaining >= 0 && Remaining <= 100; } }
        public double BarValue { get { return Known ? Remaining.Value : 0; } }
        public string Percent { get { return (Known ? BarValue.ToString("0.##") + "%" : Disabled ? "停用" : "未提供") + (Stale ? " 舊" : ""); } }
        public string ResetText
        {
            get
            {
                if (Manual > DateTimeOffset.UtcNow) return "手動  " + Manual.Value.LocalDateTime.ToString("MM/dd HH:mm");
                return String.IsNullOrWhiteSpace(Reset) ? "設定重置時間" : "系統  " + Reset;
            }
        }
        public Brush Color { get { return !Known ? RosterTheme.Muted : BarValue <= 15 ? RosterTheme.Warning : RosterTheme.Primary; } }
    }

    public sealed class QuotaCard
    {
        public string Agent { get; set; }
        public string Provider { get; set; }
        public int SnapshotSize { get; set; }
        public string Profile { get; set; }
        public string Identity { get; set; }
        public bool Disabled { get; set; }
        public bool SignedOut { get; set; }
        public bool Uncertain { get; set; }
        public bool CanLogin { get; set; }
        public bool CanAdd { get; set; }
        public bool HasAction { get { return !Disabled && (CanLogin || CanAdd) && (Provider == "claude" || Provider == "antigravity"); } }
        public string ActionText { get { return CanAdd ? "加入代理" : Provider == "claude" ? "官方登入" : "開啟 Antigravity CLI 登入或管理"; } }
        internal string LastStatus;

        // Presentation only. Never feed stale samples to routing or account selection.
        internal static QuotaCard[] Merge(QuotaCard[] previous, QuotaCard[] incoming)
        {
            var result = incoming.ToList();
            bool complete = incoming.Length > 0 && incoming.All(c => c.SnapshotSize == incoming.Length);
            foreach (var old in previous.Where(c => c.Provider == "antigravity" || c.Provider == "claude"))
            {
                if (old.CanAdd) continue;
                var card = result.FirstOrDefault(c => c.Agent == old.Agent);
                if (card == null)
                {
                    if (complete || result.Any(c => c.Provider == old.Provider && c.CanAdd)) continue;
                    card = new QuotaCard { Name = old.Name, Source = old.Source, Agent = old.Agent, Provider = old.Provider,
                        Profile = old.Profile, Disabled = old.Disabled, SignedOut = old.SignedOut,
                        Lines = new QuotaLine[0], Note = "未取得最新狀態。", Uncertain = true };
                    if (old.Disabled || old.SignedOut) card.Note = old.Uncertain ? old.Note : card.Note + " 上次狀態（已過期）：" + old.Note;
                    result.Add(card);
                }
                if (card.Provider != old.Provider || card.Profile != old.Profile || old.Disabled || old.SignedOut || card.Disabled || card.CanAdd || card.SignedOut ||
                    (!String.IsNullOrEmpty(card.Identity) && card.Identity != old.Identity)) continue;
                if (String.IsNullOrEmpty(card.Identity)) card.Identity = old.Identity;
                if (card.Uncertain && old.Provider == "claude")
                {
                    card.LastStatus = old.Uncertain ? old.LastStatus : old.Note;
                    if (!String.IsNullOrEmpty(card.LastStatus)) card.Note += " 上次狀態（已過期）：" + card.LastStatus;
                }
                var lines = card.Lines.ToList();
                foreach (var line in old.Lines)
                {
                    var index = lines.FindIndex(l => l.Pool == line.Pool && l.Window == line.Window &&
                        (line.Editable || line.Label == l.Label));
                    if (index >= 0 && (!line.Known || lines[index].Known || lines[index].Disabled)) continue;
                    var retained = line.AsStale();
                    if (index < 0) lines.Add(retained);
                    else lines[index] = retained;
                }
                if (lines.Any(l => l.Stale)) card.Note += " 標示「舊」的額度為上次資料，已過期。";
                card.Lines = lines.ToArray();
            }
            return result.ToArray();
        }

        public string Name { get; set; }
        public string Source { get; set; }
        public string Note { get; set; }
        public QuotaLine[] Lines { get; set; }
        public bool HasNote { get { return !String.IsNullOrWhiteSpace(Note); } }

        internal static QuotaCard FromAccount(Account account, string status, AccountUsage usage, string note)
        {
            var lines = new List<QuotaLine>();
            Action<string, string, UsageWindow> add = (label, period, window) =>
            {
                if (window == null) return;
                lines.Add(new QuotaLine { Owner = account.Id, Pool = "codex", Window = period, Label = label,
                    ReportedReset = window.ResetsAt.HasValue ? window.ResetsAt.Value.ToString("o") : null, Remaining = window.RemainingPercent,
                    Reset = window.ResetsAt.HasValue ? window.ResetsAt.Value.ToLocalTime().ToString("MM/dd HH:mm") : "" });
            };
            if (usage != null)
            {
                add("5 小時", "five_hour", usage.FiveHour);
                add("每週", "weekly", usage.Weekly);
                note = usage.HasMalformedData ? "部分額度資料異常" : lines.Count == 0 ? "未提供用量上限" : "";
            }
            return new QuotaCard { Name = account.DisplayName, Source = "Codex · " + account.Plan.ToUpperInvariant() + " · " + status,
                Note = note, Lines = lines.ToArray() };
        }
    }

    public sealed partial class MainView
    {
        private readonly DispatcherTimer quotaTimer = new DispatcherTimer { Interval = TimeSpan.FromMinutes(1) };
        private CancellationTokenSource quotaRequest;

        private void InitializeQuotaPage()
        {
            Element<Grid>("AccountsPage").AddHandler(Button.ClickEvent, new RoutedEventHandler(async delegate(object sender, RoutedEventArgs e)
            {
                var button = e.OriginalSource as Button;
                var line = button == null ? null : button.DataContext as QuotaLine;
                if (line != null && line.Editable) OpenResetEditor(line, false);
                var card = button == null ? null : button.DataContext as QuotaCard;
                if (card != null && card.HasAction && !demo) await ManageProvider(card);
            }));
            Click("AccountsNav", delegate { ShowQuotaPage(); });
            quotaTimer.Tick += async delegate { await UpdateQuotaPage(false, true); };
            Window.Closed += delegate { StopQuotaPage(); };
        }

        private void StopQuotaPage()
        {
            quotaTimer.Stop();
            if (quotaRequest != null) quotaRequest.Cancel();
            quotaRequest = null;
        }

        private bool managingProvider;
        private async Task ManageProvider(QuotaCard card)
        {
            if (managingProvider) return;
            managingProvider = true;
            StopQuotaPage();
            var status = Element<TextBlock>("QuotaStatus");
            status.Text = card.CanAdd ? "正在加入代理…" : "請在官方終端機完成登入或管理，結束後會自動更新。";
            string result = null;
            try
            {
                var command = card.CanAdd ? "add-agent " + card.Provider + " " + card.Provider :
                    "auth " + card.Agent + " --provider " + card.Provider;
                result = await BridgeQuotaReader.RoutingAsync(command, null, CancellationToken.None);
            }
            catch (ArgumentException) { }
            finally { managingProvider = false; }
            if (closing) return;
            if (Element<Grid>("AccountsPage").Visibility == Visibility.Visible)
            {
                quotaTimer.Start();
                await UpdateQuotaPage(true);
                if (String.IsNullOrEmpty(result)) status.Text += " 操作未完成，請確認代理設定與 CLI。";
            }
            else if (!routingBusy) await LoadRouting(true);
        }

        internal async void ShowQuotaPage()
        {
            Element<Grid>("AccountsPage").Visibility = Visibility.Visible;
            Element<Grid>("RoutingPage").Visibility = Visibility.Collapsed;
            foreach (var name in new[] { "AccountsNav", "RoutingNav" })
            {
                var button = Element<Button>(name);
                bool selected = name == "AccountsNav";
                button.Background = selected ? RosterTheme.Primary : Brushes.Transparent;
                button.Foreground = selected ? Brushes.White : RosterTheme.Ink;
            }
            if (!demo) quotaTimer.Start();
            await UpdateQuotaPage(false);
        }

        private static QuotaLine ExampleLine(string label, string pool, string window, double remaining, int hours)
        {
            var when = DateTimeOffset.Now.AddHours(hours);
            return new QuotaLine { Owner = "agent:antigravity", Agent = "antigravity", Pool = pool, Window = window,
                Label = label, Remaining = remaining, Reset = hours == 0 ? "" : when.ToString("MM/dd HH:mm"),
                ReportedReset = hours == 0 ? null : when.ToString("o") };
        }

        private static QuotaCard[] ExampleBridgeCards()
        {
            return new[] {
                new QuotaCard { Name = "Claude Code", Provider = "claude", Agent = "claude", Source = "Claude Code · claude",
                    CanLogin = true, Note = "示範：CLI 已登入，CLI 不提供剩餘額度。", Lines = new QuotaLine[0] },
                new QuotaCard { Name = "Antigravity", Provider = "antigravity", Agent = "antigravity", CanLogin = true, Source = "Google · antigravity", Lines = new[] {
                    ExampleLine("Gemini · 5 小時", "gemini", "five_hour", 86.3, 3),
                    ExampleLine("Gemini · 每週", "gemini", "weekly", 63.8, 144),
                    ExampleLine("Claude 與 GPT · 5 小時", "claude_gpt", "five_hour", 100, 0),
                    ExampleLine("Claude 與 GPT · 每週", "claude_gpt", "weekly", 12.5, 96) } }
            };
        }

        private async Task<QuotaCard> ReadRosterCard(AccountRow row, bool force, CancellationToken token)
        {
            var account = row.Account;
            var cached = row.Usage;
            if (demo || (!force && cached != null && cached.GetAvailability(DateTimeOffset.UtcNow, TimeSpan.FromSeconds(10)) != UsageAvailability.Unknown))
                return QuotaCard.FromAccount(account, row.Status, cached, row.UsageNote);
            try
            {
                var usage = await Task.Run(async delegate
                {
                    using (var session = new UsageSession())
                        return await session.ReadAsync(Installation.CliExe(), storage, account, token).ConfigureAwait(false);
                }, token);
                token.ThrowIfCancellationRequested();
                if (List.Items.Contains(row) && !OperationsBusy && !row.IsUsageRefreshing && row.Usage == cached && account.Auth == row.Account.Auth)
                    row.SetUsage(usage);
                return QuotaCard.FromAccount(account, row.Status, usage, "");
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception error)
            {
                token.ThrowIfCancellationRequested();
                if (List.Items.Contains(row) && !OperationsBusy && !row.IsUsageRefreshing && row.Usage == cached)
                    row.UsageFailed("無法更新額度。");
                return QuotaCard.FromAccount(account, row.Status, null, error is UserError ? error.Message : "無法讀取額度，請稍後重試。");
            }
        }

        private async Task UpdateQuotaPage(bool force, bool periodic = false)
        {
            if (managingProvider || quotaRequest != null || Element<Grid>("AccountsPage").Visibility != Visibility.Visible) return;
            var request = quotaRequest = new CancellationTokenSource();
            var token = request.Token;
            var status = Element<TextBlock>("QuotaStatus");
            var refresh = Element<Button>("UsageButton");
            refresh.IsEnabled = false;
            status.Text = "正在查詢各帳號剩餘額度…";
            try
            {
                await LoadResetSnapshot(token);
                token.ThrowIfCancellationRequested();
                var rows = List.Items.Cast<AccountRow>().ToList();
                var bridge = demo ? Task.FromResult(ExampleBridgeCards()) : BridgeQuotaReader.ReadAsync(token);
                var active = current;
                if (!demo)
                {
                    try
                    {
                        string raw = Files.ReadAuth(Path.Combine(home, "auth.json"));
                        active = raw == null ? null : Account.Parse(raw);
                    }
                    catch { active = null; }
                }
                QuotaCard unsaved = null;
                if (active != null && !rows.Any(r => r.Account.Id == active.Id && !r.Account.PendingLogin))
                    unsaved = await ReadRosterCard(new AccountRow { Account = active, Status = "目前登入" }, force, token);

                var extra = await bridge;
                token.ThrowIfCancellationRequested();
                var saved = List.Items.Cast<AccountRow>().Select(r => r.Account.Id).ToList();
                if (unsaved != null) saved.Add(active.Id);
                var items = QuotaCard.Merge(quotaCards, extra)
                    .Where(c => c.Provider != "codex" || !saved.Contains(c.Identity)).ToList();
                if (unsaved != null && !List.Items.Cast<AccountRow>().Any(r => r.Account.Id == active.Id && !r.Account.PendingLogin))
                    items.Insert(0, unsaved);
                ShowQuotaCards(items);

                // Initial and manual refresh already query saved rows in RefreshUsage.
                if (periodic)
                    foreach (var row in rows)
                    {
                        if (OperationsBusy || (automatic != null && automatic.IsRunning) || !List.Items.Contains(row)) break;
                        if (!row.IsUsageRefreshing) await ReadRosterCard(row, false, token);
                    }
                token.ThrowIfCancellationRequested();
                status.Text = (demo ? "示範資料" : "查詢完成 " + DateTime.Now.ToString("HH:mm:ss")) +
                    "   ·   每分鐘更新，點選時間可編輯預計重置時間（本機時間）";
            }
            catch (OperationCanceledException) { }
            catch { if (!token.IsCancellationRequested) status.Text = "部分額度查詢失敗，請稍後重新整理。"; }
            finally
            {
                if (quotaRequest == request) { quotaRequest = null; refresh.IsEnabled = !OperationsBusy; }
                request.Dispose();
            }
        }
    }
}
