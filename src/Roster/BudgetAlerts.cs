using System;
using System.Linq;
using System.Collections.Generic;
using System.IO;
using System.Globalization;
using System.Windows.Media;
using Microsoft.Win32;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace CodexAccountSwitcher
{
    public sealed class BudgetAccount
    {
        public string Account { get; set; }
        public string Role { get; set; }
        public string Day { get; set; }
        public double? Remaining { get; set; }
        public double? ApiRemaining { get; set; }
        public double? DailyAvailable { get; set; }
        public int? ReserveDays { get; set; }
        public bool? HasFiveHour { get; set; }
        public bool Fresh { get; set; }
        public string EffectiveReset { get; set; }
        public string ReportedReset { get; set; }
        public string ResetSource { get; set; }
        public double? Threshold { get; set; }
        public int? Days { get; set; }
        public bool Paused { get; set; }
        public bool Override { get; set; }
        public bool Acknowledged { get; set; }
        public bool Warn { get; set; }
    }
    public sealed class BudgetResponse
    {
        public string Day { get; set; }
        public BudgetAccount[] Accounts { get; set; }
        public string Error { get; set; }
    }
    public sealed class BudgetActionResponse
    {
        public BudgetAccount AccountState { get; set; }
        public bool Ok { get; set; }
        public string Error { get; set; }
    }

    public sealed partial class MainView
    {
        private readonly DispatcherTimer budgetTimer = new DispatcherTimer { Interval = TimeSpan.FromMinutes(1) };
        private readonly CancellationTokenSource budgetLifetime = new CancellationTokenSource();
        private BudgetAccount[] budgetAccounts = new BudgetAccount[0];
        private bool budgetBusy;
        private string budgetWakeCommand;
        private string budgetActiveDay;
        private readonly WakeActivity budgetWakeActivity = new WakeActivity();
        private Window budgetDialog;
        private BudgetAccount budgetDialogAccount;

        private void InitializeBudgetAlerts()
        {
            Click("BudgetPlan", delegate {
                var panel = Element<StackPanel>("BudgetPanel");
                bool show = panel.Visibility != Visibility.Visible;
                panel.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
                Element<Button>("BudgetPlan").Content = show ? "收起額度規劃" : "額度規劃";
                if (show)
                {

                    RenderBudgetEditors();
                    panel.BringIntoView();
                }
            });
            Click("BudgetAllow", async delegate { await AllowBudget(); });
            resetExpiry.Tick += async delegate
            {
                SetResetSnapshot(resetSnapshot);
                ShowQuotaCards(quotaCards);
                if (budgetAccounts.Any(a => a.ResetSource == "manual" && ResetInstant(a.EffectiveReset) <= DateTimeOffset.UtcNow))
                    await RefreshBudget();
            };
            Window.Closed += delegate { resetExpiry.Stop(); };
            budgetTimer.Tick += async delegate { await RefreshBudget(budgetWakeActivity.Poll() ? "budget-wake-rest" : "budget-status"); };
            Window.Loaded += async delegate { if (!demo) { budgetTimer.Start(); await RefreshBudget("budget-wake"); } };
            if (!demo)
            {
                SystemEvents.SessionSwitch += OnBudgetSessionSwitch;
                SystemEvents.PowerModeChanged += OnBudgetPowerModeChanged;
            }
            Window.Closed += delegate { if (!demo) { SystemEvents.SessionSwitch -= OnBudgetSessionSwitch; SystemEvents.PowerModeChanged -= OnBudgetPowerModeChanged; } budgetTimer.Stop(); budgetLifetime.Cancel(); if (budgetDialog != null) budgetDialog.Close(); };
            if (demo) Element<TextBlock>("BudgetStatus").Text = "預算狀態僅在實際使用時顯示。";
        }

        private void OnBudgetSessionSwitch(object sender, SessionSwitchEventArgs args)
        {
            if (demo || budgetLifetime.IsCancellationRequested) return;
            if (args.Reason == SessionSwitchReason.SessionLock) { Window.Dispatcher.BeginInvoke(new Action(delegate { budgetWakeActivity.MarkAway(); })); return; }
            if (args.Reason != SessionSwitchReason.SessionUnlock) return;
            Window.Dispatcher.BeginInvoke(new Action(async delegate { await RefreshBudget(budgetWakeActivity.ReturnFromAway() ? "budget-wake-rest" : "budget-wake"); }));
        }
        private void OnBudgetPowerModeChanged(object sender, PowerModeChangedEventArgs args)
        {
            if (args.Mode == PowerModes.Suspend) Window.Dispatcher.BeginInvoke(new Action(delegate { budgetWakeActivity.MarkSuspended(); }));
            else if (args.Mode == PowerModes.Resume) Window.Dispatcher.BeginInvoke(new Action(delegate { budgetWakeActivity.Resume(); }));
        }
        private bool IsBudgetSecondaryPaused(string accountId)
        {
            return budgetAccounts.Any(a => a != null && a.Account == accountId && a.Role == "secondary" && a.Day == budgetActiveDay && a.Paused && !a.Override);
        }
        private bool BudgetPrimaryPreferred(string accountId)
        {
            return budgetAccounts.Any(a => a.Role == "secondary" && IsBudgetSecondaryPaused(a.Account))
                && budgetAccounts.Any(a => a.Account == accountId && a.Role == "primary" && a.Day == budgetActiveDay);
        }
        private string BudgetName(BudgetAccount account)
        {
            var row = List.Items.Cast<AccountRow>().FirstOrDefault(r => r.Account != null && r.Account.Id == account.Account);
            return row == null ? (account.Role == "secondary" ? "副帳號" : "主帳號") : row.Account.DisplayName;
        }
        private async Task RefreshBudget(string command = "budget-status")
        {
            if (demo || budgetLifetime.IsCancellationRequested) return;
            if (budgetBusy) { if (command != "budget-status" && (command == "budget-wake-rest" || budgetWakeCommand == null)) budgetWakeCommand = command; return; }
            budgetBusy = true;
            int revision = weeklyEditRevision;
            try
            {
                string raw = await BridgeQuotaReader.RoutingAsync(command, null, budgetLifetime.Token);
                if (budgetLifetime.IsCancellationRequested || revision != weeklyEditRevision) return;
                var response = String.IsNullOrEmpty(raw) ? null : Json.Decode<BudgetResponse>(raw);
                if (response == null || !String.IsNullOrEmpty(response.Error) || String.IsNullOrEmpty(response.Day) || response.Accounts == null)
                {
                    // Retain today's known pause while the service is unavailable.
                    BudgetRefreshFailed();
                    return;
                }
                budgetActiveDay = response.Day;
                budgetAccounts = response.Accounts.Where(a => a != null && a.Day == budgetActiveDay).ToArray();
                PresentBudget();
            }
            catch (OperationCanceledException) { }
            catch (Exception) { if (!budgetLifetime.IsCancellationRequested) BudgetRefreshFailed(); }
            finally { budgetBusy = false; DrainBudgetWake(); }
        }

        private void BudgetRefreshFailed()
        {
            Element<Button>("BudgetAllow").Visibility = Visibility.Collapsed;
            Element<TextBlock>("BudgetStatus").Text = "無法更新每日預算，請稍後再試。";
            Element<StackPanel>("BudgetEditors").Visibility = Visibility.Collapsed;
        }

        private void PresentBudget()
        {
            Element<StackPanel>("BudgetEditors").Visibility = Visibility.Visible;
            RenderBudgetEditors();
            var secondary = budgetAccounts.FirstOrDefault(a => a.Role == "secondary");
            Element<TextBlock>("BudgetStatus").Text = secondary == null ? "尚無副帳號預算狀態。" :
                BudgetName(secondary) + (secondary.Override ? "：今天已允許使用。" : secondary.Paused ? "：已達每日預算門檻，暫停使用。" : "：目前未因每日預算暫停。");
            Element<Button>("BudgetAllow").Visibility = secondary != null && secondary.Paused && !secondary.Override ? Visibility.Visible : Visibility.Collapsed;
            if (budgetDialog != null && (budgetDialogAccount.Day != budgetActiveDay || !budgetAccounts.Any(a => a.Account == budgetDialogAccount.Account && a.Role == budgetDialogAccount.Role && a.EffectiveReset == budgetDialogAccount.EffectiveReset && a.Day == budgetDialogAccount.Day && a.Warn && !a.Acknowledged))) budgetDialog.Close();
            if (budgetDialog == null)
            {
                var warning = budgetAccounts.FirstOrDefault(a => a.Warn && !a.Acknowledged);
                if (warning != null) ShowBudgetWarning(warning);
            }
        }

        private void ExampleBudget()
        {
            var ids = List.Items.Cast<AccountRow>().Select(r => r.Account.Id).ToArray();
            var now = DateTimeOffset.Now;
            budgetAccounts = new[] {
                new BudgetAccount { Account = ids[0], Role = "primary", ApiRemaining = 60, HasFiveHour = true,
                    Fresh = true, ResetSource = "system", EffectiveReset = now.AddDays(6).ToString("o"), ReportedReset = now.AddDays(6).ToString("o") },
                new BudgetAccount { Account = ids[1], Role = "secondary", ApiRemaining = 90, HasFiveHour = false,
                    Fresh = true, ResetSource = "manual", EffectiveReset = now.AddDays(3).ToString("o"), ReportedReset = now.AddDays(4).ToString("o"),
                    ReserveDays = 3, DailyAvailable = 54 }
            };
        }

        private static DateTime? LocalReset(string raw)
        {
            var instant = ResetInstant(raw);
            return instant.HasValue ? (DateTime?)instant.Value.LocalDateTime : null;
        }

        internal static bool TryBudgetTime(string date, string time, out DateTimeOffset reset)
        {
            reset = default(DateTimeOffset);
            DateTime local;
            if (!DateTime.TryParseExact(date.Trim() + " " + time.Trim(), "yyyy-MM-dd HH:mm",
                CultureInfo.InvariantCulture, DateTimeStyles.None, out local) ||
                TimeZoneInfo.Local.IsInvalidTime(local) || TimeZoneInfo.Local.IsAmbiguousTime(local)) return false;
            var now = DateTimeOffset.Now;
            if (local.Date < now.Date || local.Date > now.Date.AddDays(8)) return false;
            reset = new DateTimeOffset(local);
            return reset > now && reset <= now.AddDays(7);
        }

        public sealed class ManualReset
        {
            public string Owner { get; set; }
            public string Pool { get; set; }
            public string Window { get; set; }
            public string ResetAt { get; set; }
            internal bool Matches(QuotaLine line)
            { return Owner == line.Owner && Pool == line.Pool && Window == line.Window; }
        }

        public sealed class ResetSnapshot
        {
            public bool Ok { get; set; }
            public string Error { get; set; }
            public string Day { get; set; }
            public string Primary { get; set; }
            public string Secondary { get; set; }
            public ManualReset[] Resets { get; set; }
            public BudgetAccount AccountState { get; set; }
            internal string Role(string owner)
            { return owner == Primary ? "primary" : owner == Secondary ? "secondary" : "unassigned"; }
        }

        private int weeklyEditRevision;
        private ResetSnapshot resetSnapshot;
        private readonly DispatcherTimer resetExpiry = new DispatcherTimer();

        private void SetResetSnapshot(ResetSnapshot snapshot)
        {
            resetSnapshot = snapshot;
            resetExpiry.Stop();
            var now = DateTimeOffset.UtcNow;
            var next = snapshot.Resets.Select(r => ResetInstant(r.ResetAt)).Where(t => t > now).Min();
            if (next.HasValue)
            {
                resetExpiry.Interval = next.Value - now + TimeSpan.FromMilliseconds(100);
                resetExpiry.Start();
            }
            RenderBudgetEditors();
        }

        private static DateTimeOffset? ResetInstant(string raw)
        {
            DateTimeOffset stamp;
            return DateTimeOffset.TryParse(raw, CultureInfo.InvariantCulture, DateTimeStyles.None, out stamp)
                ? (DateTimeOffset?)stamp : null;
        }

        private QuotaCard[] quotaCards = new QuotaCard[0];
        private async Task LoadResetSnapshot(CancellationToken token)
        {
            if (demo)
            {
                if (resetSnapshot != null) return;
                ExampleBudget();
                SetResetSnapshot(new ResetSnapshot { Ok = true, Primary = budgetAccounts[0].Account, Secondary = budgetAccounts[1].Account,
                    Resets = new[] { new ManualReset { Owner = budgetAccounts[1].Account, Pool = "codex", Window = "weekly",
                        ResetAt = budgetAccounts[1].EffectiveReset } } });
                return;
            }
            var previous = resetSnapshot;
            try
            {
                var raw = await BridgeQuotaReader.RoutingAsync("quota-resets", null, token);
                token.ThrowIfCancellationRequested();
                var snapshot = String.IsNullOrEmpty(raw) ? null : Json.Decode<ResetSnapshot>(raw);
                if (snapshot != null && snapshot.Ok && snapshot.Resets != null && resetSnapshot == previous)
                    SetResetSnapshot(snapshot);
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception) { /* Keep the last snapshot while Bridge is offline. */ }
        }

        private void ApplyReset(QuotaLine line)
        {
            var edit = resetSnapshot == null ? null : resetSnapshot.Resets.FirstOrDefault(r => r.Matches(line));
            line.Manual = edit == null ? null : ResetInstant(edit.ResetAt);
            if (resetSnapshot == null && line.Pool == "codex" && line.Window == "weekly")
            {
                var account = budgetAccounts.FirstOrDefault(a => a.Account == line.Owner && a.ResetSource == "manual");
                if (account != null) line.Manual = ResetInstant(account.EffectiveReset);
            }
        }

        private void ShowQuotaCards(IEnumerable<QuotaCard> items)
        {
            foreach (AccountRow row in List.Items)
                if (row.Usage != null) row.UpdateLines();
            quotaCards = items.ToArray();
            foreach (var card in quotaCards)
                foreach (var line in card.Lines)
                {
                    line.Title = card.Name + (String.IsNullOrEmpty(line.Agent) ? "" : " · " + line.Agent) + " · " + line.Label;
                    ApplyReset(line);
                }
            Element<ItemsControl>("QuotaCards").ItemsSource = quotaCards;
        }

        private void RenderBudgetEditors()
        {
            if (Element<StackPanel>("BudgetPanel").Visibility != Visibility.Visible) return;
            var panel = Element<StackPanel>("BudgetEditors");
            panel.Children.Clear();
            foreach (var row in budgetAccounts)
            {
                string role = row.Role == "primary" ? "主帳號" : "副帳號";
                string name = BudgetName(row);
                var reported = LocalReset(row.ReportedReset);
                var line = new QuotaLine { Owner = row.Account, Pool = "codex", Window = "weekly",
                    Title = role + " · " + (name == role ? row.Account.Substring(0, 8) : name) + " · 每週",
                    ReportedReset = row.ReportedReset, Reset = reported.HasValue ? reported.Value.ToString("MM/dd HH:mm") : "" };
                ApplyReset(line);
                var button = new Button { Content = line.ResetText, Foreground = RosterTheme.Primary,
                    Padding = new Thickness(10,6,10,6), Margin = new Thickness(12,0,0,0), VerticalAlignment = VerticalAlignment.Center };
                button.Click += delegate { OpenResetEditor(line, true); };
                var summary = new StackPanel();
                summary.Children.Add(new TextBlock { Text = line.Title, FontWeight = FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap });
                summary.Children.Add(new TextBlock { Foreground = RosterTheme.Muted, TextWrapping = TextWrapping.Wrap,
                    Text = (row.Fresh ? "API 剩餘 " : "上次剩餘 ") + (row.ApiRemaining.HasValue ? row.ApiRemaining.Value.ToString("0.##") + "%" : "未知")
                    + (row.HasFiveHour == true ? "    含 5 小時額度，免用每日預留規則" : row.DailyAvailable.HasValue ?
                       String.Format("    預留 {0} 天 × 12%    今日可用 {1:0.##}%", row.ReserveDays, row.DailyAvailable) : "    資料不足，暫無每日規劃") });
                var dock = new DockPanel { Margin = new Thickness(0,12,0,0) };
                DockPanel.SetDock(button, Dock.Right);
                dock.Children.Add(button);
                dock.Children.Add(summary);
                panel.Children.Add(dock);
            }
        }

        private static TextBox ResetField(int width, string label, string value)
        {
            var input = new TextBox { Width = width, Padding = new Thickness(8,6,8,6), Margin = new Thickness(0,0,10,0),
                BorderBrush = RosterTheme.SoftGold, Text = value, ToolTip = label, MaxLength = 16 };
            System.Windows.Automation.AutomationProperties.SetName(input, label);
            return input;
        }

        private void OpenResetEditor(QuotaLine line, bool budgetRow)
        {
            var snapshot = resetSnapshot;
            string expectedRole = snapshot == null ? null : snapshot.Role(line.Owner);
            var dialog = CreateThemedDialog("預計重置時間", 430);
            dialog.SizeToContent = SizeToContent.Height;
            var panel = new StackPanel { Margin = new Thickness(24) };
            var reported = LocalReset(line.ReportedReset);
            var manual = line.Manual > DateTimeOffset.UtcNow ? (DateTime?)line.Manual.Value.LocalDateTime : null;
            var initial = manual ?? (reported > DateTime.Now ? reported.Value : DateTime.Now.AddHours(1));
            panel.Children.Add(new TextBlock { Text = line.Title, FontSize = 16, FontWeight = FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap });
            panel.Children.Add(new TextBlock { Text = "系統回報  " + (reported.HasValue ? reported.Value.ToString("yyyy-MM-dd HH:mm") : "未提供")
                + (manual.HasValue ? "    手動優先" : ""), Foreground = RosterTheme.Primary, Margin = new Thickness(0,8,0,16) });
            panel.Children.Add(new TextBlock { Text = "本機時間  yyyy-MM-dd  HH:mm", Foreground = RosterTheme.Muted });
            var date = ResetField(140, "重置日期", initial.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture));
            var time = ResetField(85, "重置時間", initial.ToString("HH:mm", CultureInfo.InvariantCulture));
            var fields = new WrapPanel { Margin = new Thickness(0,6,0,10) };
            fields.Children.Add(date); fields.Children.Add(time); panel.Children.Add(fields);
            var feedback = new TextBlock { TextWrapping = TextWrapping.Wrap, Foreground = RosterTheme.Muted,
                Text = demo ? "示範資料，變更僅供預覽。" : "手動時間優先，清除或到期後恢復系統回報。" };
            panel.Children.Add(feedback);
            var actions = new WrapPanel { HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0,18,0,0) };
            var clear = new Button { Content = "清除", IsEnabled = manual.HasValue };
            var cancel = new Button { Content = "取消", IsCancel = true, Margin = new Thickness(10,0,10,0) };
            var save = new Button { Content = "儲存", Background = RosterTheme.Primary, Foreground = Brushes.White, IsDefault = true };
            actions.Children.Add(clear); actions.Children.Add(cancel); actions.Children.Add(save); panel.Children.Add(actions);
            dialog.Content = panel;
            RoutedEventHandler submit = async delegate(object sender, RoutedEventArgs args)
            {
                DateTimeOffset value = default(DateTimeOffset);
                if (sender != clear && !TryBudgetTime(date.Text, time.Text, out value))
                { feedback.Text = "請輸入未來 7 天內的有效本機時間，避開夏令時間跳過或重複的時段。"; return; }
                if (snapshot == null || resetSnapshot == null || snapshot.Day != resetSnapshot.Day ||
                    expectedRole != resetSnapshot.Role(line.Owner) || !ValidResetTarget(line, budgetRow, snapshot))
                { feedback.Text = "無法確認帳號或額度，請重新整理。"; return; }
                panel.IsEnabled = false;
                try
                {
                    string stamp = sender == clear ? null : value.UtcDateTime.ToString("o", CultureInfo.InvariantCulture);
                    if (demo)
                    {
                        var edits = resetSnapshot.Resets.Where(r => !r.Matches(line)).ToList();
                        if (stamp != null) edits.Add(new ManualReset { Owner = line.Owner, Pool = line.Pool, Window = line.Window, ResetAt = stamp });
                        resetSnapshot.Resets = edits.ToArray();
                        SetResetSnapshot(resetSnapshot);
                    }
                    else
                    {
                        var raw = await BridgeQuotaReader.RoutingAsync("quota-reset", Json.Encode(new {
                            line.Owner, line.Pool, line.Window, Agent = line.Agent ?? "", snapshot.Day,
                            Role = expectedRole, ResetAt = stamp
                        }), budgetLifetime.Token);
                        var response = String.IsNullOrEmpty(raw) ? null : Json.Decode<ResetSnapshot>(raw);
                        if (response == null || !response.Ok || response.Resets == null)
                        { feedback.Text = response == null ? "無法儲存，請重新整理。" : response.Error; return; }
                        SetResetSnapshot(response);
                        var saved = response.AccountState;
                        if (saved != null && saved.Account == line.Owner && saved.Day == budgetActiveDay)
                        {
                            int index = Array.FindIndex(budgetAccounts, a => a.Account == saved.Account && a.Role == saved.Role);
                            if (index >= 0) budgetAccounts[index] = saved;
                        }
                    }
                    ShowQuotaCards(quotaCards);
                    if (dialog.IsVisible) dialog.Close();
                    if (!demo && line.Pool == "codex" && line.Window == "weekly" && expectedRole != "unassigned")
                    {
                        weeklyEditRevision++;
                        PresentBudget();
                        if (budgetBusy) budgetWakeCommand = budgetWakeCommand ?? "budget-status";
                        else await RefreshBudget();
                    }
                }
                catch (OperationCanceledException) { }
                catch (Exception) { feedback.Text = "無法確認儲存結果，請重新整理。"; }
                finally { panel.IsEnabled = true; }
            };
            clear.Click += submit; save.Click += submit;
            dialog.ShowDialog();
        }

        private bool ValidResetTarget(QuotaLine line, bool budgetRow, ResetSnapshot snapshot)
        {
            if (budgetRow)
                return budgetAccounts.Any(a => a.Account == line.Owner && a.Day == snapshot.Day && a.Role == snapshot.Role(line.Owner));
            var lines = quotaCards.SelectMany(c => c.Lines).Concat(
                List.Items.Cast<AccountRow>().Where(r => r.Lines != null).SelectMany(r => r.Lines));
            if (!lines.Any(l => l.Owner == line.Owner && l.Agent == line.Agent &&
                    l.Pool == line.Pool && l.Window == line.Window)) return false;
            if (!String.IsNullOrEmpty(line.Agent) || List.Items.Cast<AccountRow>().Any(r => !r.Account.PendingLogin && r.Account.Id == line.Owner)) return true;
            try { return Account.Parse(Files.ReadAuth(Path.Combine(home, "auth.json"))).Id == line.Owner; }
            catch { return false; }
        }

        private void DrainBudgetWake()
        {
            if (String.IsNullOrEmpty(budgetWakeCommand) || budgetLifetime.IsCancellationRequested) return;
            string command = budgetWakeCommand; budgetWakeCommand = null;
            Window.Dispatcher.BeginInvoke(new Action(async delegate { await RefreshBudget(command); }));
        }
        private void ShowBudgetWarning(BudgetAccount account)
        {
            var dialog = CreateThemedDialog("每日預算提醒", 440);
            dialog.Height = 265;
            var panel = new StackPanel { Margin = new Thickness(24) };
            string remaining = account.Remaining.HasValue ? account.Remaining.Value.ToString("0.##") + "%" : "未知";
            panel.Children.Add(new TextBlock { Text = BudgetName(account) + "觸及門檻時剩餘 " + remaining + "，已達每日預算提醒門檻。", TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 15) });
            string rule = String.Format("距每週重設還有 {0} 天，門檻為 12% × {0} = {1}%。", account.Days, account.Threshold);
            rule += account.Role == "primary" ? "主帳號可繼續使用。" : account.Override ? "今天已手動允許副帳號。" : "副帳號今日暫停，需使用時可在我的帳號開啟。";
            var detail = new TextBlock { Text = rule, TextWrapping = TextWrapping.Wrap, Foreground = RosterTheme.Muted }; panel.Children.Add(detail);
            var confirm = new Button { Content = "我知道了", HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 12, 0, 0) };
            panel.Children.Add(confirm); dialog.Content = panel;
            budgetDialog = dialog; budgetDialogAccount = account;
            dialog.Closed += delegate { if (budgetDialog == dialog) { budgetDialog = null; budgetDialogAccount = null; } };
            confirm.Click += async delegate
            {
                if (account.Day != budgetActiveDay || budgetLifetime.IsCancellationRequested) { dialog.Close(); return; }
                confirm.IsEnabled = false;
                try
                {
                    var raw = await BridgeQuotaReader.RoutingAsync("budget-ack", Json.Encode(new { account.Account, account.Day }), budgetLifetime.Token);
                    var result = String.IsNullOrEmpty(raw) ? null : Json.Decode<BudgetActionResponse>(raw);
                    if (result != null && result.Ok) { account.Acknowledged = true; dialog.Close(); await RefreshBudget(); }
                    else { detail.Text = "無法儲存確認，請稍後再試。"; confirm.IsEnabled = true; }
                }
                catch (OperationCanceledException) { }
                catch (Exception) { detail.Text = "無法儲存確認，請稍後再試。"; confirm.IsEnabled = true; }
            };
            dialog.Show();
        }
        private async Task AllowBudget()
        {
            if (demo || budgetBusy || budgetLifetime.IsCancellationRequested) return;
            var account = budgetAccounts.FirstOrDefault(a => a.Role == "secondary" && a.Day == budgetActiveDay && a.Paused && !a.Override);
            if (account == null) return;
            budgetBusy = true; Element<Button>("BudgetAllow").IsEnabled = false;
            bool success = false;
            try
            {
                var raw = await BridgeQuotaReader.RoutingAsync("budget-allow", Json.Encode(new { account.Account, account.Day }), budgetLifetime.Token);
                var result = String.IsNullOrEmpty(raw) ? null : Json.Decode<BudgetActionResponse>(raw);
                success = result != null && result.Ok;
                if (!success) Element<TextBlock>("BudgetStatus").Text = "無法儲存允許設定，請稍後再試。";
            }
            catch (OperationCanceledException) { }
            catch (Exception) { Element<TextBlock>("BudgetStatus").Text = "無法儲存允許設定，請稍後再試。"; }
            finally { budgetBusy = false; Element<Button>("BudgetAllow").IsEnabled = true; DrainBudgetWake(); }
            if (success) await RefreshBudget();
        }
    }
}
