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
        public string Label { get; set; }
        public string Reset { get; set; }
        public double? Remaining { get; set; }
        public bool Known { get { return Remaining.HasValue && Remaining >= 0 && Remaining <= 100; } }
        public double BarValue { get { return Known ? Remaining.Value : 0; } }
        public string Percent { get { return Known ? BarValue.ToString("0.##") + "%" : "未提供"; } }
        public string ResetText { get { return String.IsNullOrWhiteSpace(Reset) ? "未提供重設時間" : Reset + " 重設"; } }
        public Brush Color { get { return !Known ? RosterTheme.Muted : BarValue <= 15 ? RosterTheme.Warning : RosterTheme.Primary; } }
    }

    public sealed class QuotaCard
    {
        public string Name { get; set; }
        public string Source { get; set; }
        public string Note { get; set; }
        public QuotaLine[] Lines { get; set; }
        public bool HasNote { get { return !String.IsNullOrWhiteSpace(Note); } }

        internal static QuotaCard FromAccount(Account account, string status, AccountUsage usage, string note)
        {
            var lines = new List<QuotaLine>();
            Action<string, UsageWindow> add = (label, window) =>
            {
                if (window == null) return;
                lines.Add(new QuotaLine { Label = label, Remaining = window.RemainingPercent,
                    Reset = window.ResetsAt.HasValue ? window.ResetsAt.Value.ToLocalTime().ToString("MM/dd HH:mm") : "" });
            };
            if (usage != null)
            {
                add("5 小時", usage.FiveHour);
                add("每週", usage.Weekly);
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
            Click("AccountsNav", delegate { SetQuotaPage(false); });
            Click("QuotaNav", delegate { ShowQuotaPage(); });
            Click("QuotaRefresh", async delegate { await UpdateQuotaPage(true); });
            quotaTimer.Tick += async delegate { await UpdateQuotaPage(false); };
            Window.Closed += delegate { StopQuotaPage(); };
        }

        private void StopQuotaPage()
        {
            quotaTimer.Stop();
            if (quotaRequest != null) quotaRequest.Cancel();
            quotaRequest = null;
        }

        private void SetQuotaPage(bool show)
        {
            Element<Grid>("AccountsPage").Visibility = show ? Visibility.Collapsed : Visibility.Visible;
            Element<Grid>("QuotaPage").Visibility = show ? Visibility.Visible : Visibility.Collapsed;
            Element<Grid>("RoutingPage").Visibility = Visibility.Collapsed;
            foreach (var name in new[] { "AccountsNav", "QuotaNav", "RoutingNav" })
            {
                var button = Element<Button>(name);
                bool selected = show == (name == "QuotaNav");
                button.Background = selected ? RosterTheme.Primary : Brushes.Transparent;
                button.Foreground = selected ? Brushes.White : RosterTheme.Ink;
            }
            if (!show) StopQuotaPage();
        }

        internal async void ShowQuotaPage()
        {
            SetQuotaPage(true);
            if (!demo) quotaTimer.Start();
            await UpdateQuotaPage(false);
        }

        private static QuotaCard[] ExampleBridgeCards()
        {
            return new[] {
                new QuotaCard { Name = "副帳號", Source = "Codex · codex-secondary", Lines = new[] {
                    new QuotaLine { Label = "每週", Remaining = 47, Reset = "12/13 00:44" } } },
                new QuotaCard { Name = "Antigravity", Source = "Google · antigravity", Lines = new[] {
                    new QuotaLine { Label = "Gemini · 5 小時", Remaining = 86.3, Reset = "12/11 05:45" },
                    new QuotaLine { Label = "Gemini · 每週", Remaining = 63.8, Reset = "12/18 00:45" },
                    new QuotaLine { Label = "Claude 與 GPT · 5 小時", Remaining = 100 },
                    new QuotaLine { Label = "Claude 與 GPT · 每週", Remaining = 12.5, Reset = "12/16 09:30" } } }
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
                return QuotaCard.FromAccount(account, row.Status, usage, "");
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception error)
            {
                return QuotaCard.FromAccount(account, row.Status, null, error is UserError ? error.Message : "無法讀取額度，請稍後重試。");
            }
        }

        private async Task UpdateQuotaPage(bool force)
        {
            if (quotaRequest != null || Element<Grid>("QuotaPage").Visibility != Visibility.Visible) return;
            var request = quotaRequest = new CancellationTokenSource();
            var token = request.Token;
            var status = Element<TextBlock>("QuotaStatus");
            var cards = Element<ItemsControl>("QuotaCards");
            var refresh = Element<Button>("QuotaRefresh");
            refresh.IsEnabled = false;
            status.Text = "正在查詢各帳號剩餘額度…";
            try
            {
                // Snapshot membership only. Never put a bridge profile in the vault or priority list.
                var rows = List.Items.Cast<AccountRow>().ToList();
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
                if (!demo)
                {
                    var saved = active == null ? null : rows.FirstOrDefault(r => r.Account.Id == active.Id && !r.Account.PendingLogin);
                    if (saved != null && saved.Account.Auth != active.Auth)
                    {
                        active.Label = saved.Account.Label;
                        rows[rows.IndexOf(saved)] = new AccountRow { Account = active, Status = "目前登入" };
                    }
                    else if (active != null && saved == null)
                        rows.Insert(0, new AccountRow { Account = active, Status = "目前登入" });
                }
                var items = rows.Select(r => QuotaCard.FromAccount(r.Account, r.Status, r.Usage, "查詢中…")).ToList();
                var bridge = demo ? Task.FromResult(ExampleBridgeCards()) : BridgeQuotaReader.ReadAsync(token);
                cards.ItemsSource = items.ToArray();
                var pending = new List<Task>();
                pending.Add(AppendBridgeCards(bridge, items, cards, token));
                using (var limit = new SemaphoreSlim(2))
                {
                    pending.AddRange(rows.Select(async (row, index) =>
                    {
                        await limit.WaitAsync(token);
                        try
                        {
                            var card = await ReadRosterCard(row, force, token);
                            token.ThrowIfCancellationRequested();
                            items[index] = card;
                            cards.ItemsSource = items.ToArray();
                        }
                        finally { limit.Release(); }
                    }));
                    await Task.WhenAll(pending);
                }
                token.ThrowIfCancellationRequested();
                status.Text = (demo ? "示範資料" : "查詢完成 " + DateTime.Now.ToString("HH:mm:ss")) +
                    "   ·   " + items.Count + " 個帳號與代理   ·   此頁每分鐘更新";
            }
            catch (OperationCanceledException) { }
            catch { if (!token.IsCancellationRequested) status.Text = "部分額度查詢失敗，請稍後重新整理。"; }
            finally
            {
                if (quotaRequest == request) { quotaRequest = null; refresh.IsEnabled = true; }
                request.Dispose();
            }
        }

        private static async Task AppendBridgeCards(Task<QuotaCard[]> read, List<QuotaCard> items, ItemsControl cards, CancellationToken token)
        {
            var extra = await read;
            token.ThrowIfCancellationRequested();
            items.AddRange(extra);
            cards.ItemsSource = items.ToArray();
        }
    }
}
