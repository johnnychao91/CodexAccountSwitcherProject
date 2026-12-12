using System;
using System.Linq;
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
                    if (demo) ExampleBudget();
                    RenderBudgetEditors();
                    panel.BringIntoView();
                }
            });
            Click("BudgetAllow", async delegate { await AllowBudget(); });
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
            try
            {
                string raw = await BridgeQuotaReader.RoutingAsync(command, null, budgetLifetime.Token);
                if (budgetLifetime.IsCancellationRequested) return;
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
            Element<TextBlock>("BudgetFeedback").Text = "";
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
            DateTimeOffset value;
            return DateTimeOffset.TryParse(raw, CultureInfo.InvariantCulture, DateTimeStyles.None, out value)
                ? (DateTime?)value.LocalDateTime : null;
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

        private sealed class ResetEditor
        {
            internal BudgetAccount Row;
            internal readonly TextBlock Title = new TextBlock { FontWeight = FontWeights.SemiBold, FontSize = 16, TextWrapping = TextWrapping.Wrap };
            internal readonly TextBlock Source = new TextBlock { Foreground = RosterTheme.Primary, Margin = new Thickness(0,8,0,0), TextWrapping = TextWrapping.Wrap };
            internal readonly TextBlock Usage = new TextBlock { Foreground = RosterTheme.Muted, Margin = new Thickness(0,6,0,0), TextWrapping = TextWrapping.Wrap };
            internal readonly TextBox Date = Field(125, "預計重置日期 yyyy-MM-dd");
            internal readonly TextBox Time = Field(76, "本機時間 HH:mm");
            internal readonly Button Clear = new Button { Content = "清除手動設定" };
            internal bool Editing;

            private static TextBox Field(int width, string label)
            {
                var input = new TextBox { Width = width, Padding = new Thickness(8,6,8,6), Margin = new Thickness(0,0,10,0),
                    VerticalAlignment = VerticalAlignment.Center, BorderBrush = RosterTheme.SoftGold, ToolTip = label, MaxLength = 16 };
                System.Windows.Automation.AutomationProperties.SetName(input, label);
                return input;
            }

            internal Border Card(MainView view)
            {
                var save = new Button { Content = "儲存時間", Background = RosterTheme.Primary, Foreground = Brushes.White, Margin = new Thickness(0,0,10,0) };
                var fields = new WrapPanel { Margin = new Thickness(0,12,0,0) };
                fields.Children.Add(new TextBlock { Text = "本機日期與時間", VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0,0,12,0) });
                fields.Children.Add(Date); fields.Children.Add(Time); fields.Children.Add(save); fields.Children.Add(Clear);
                Date.TextChanged += delegate { Editing = true; };
                Time.TextChanged += delegate { Editing = true; };
                save.Click += async delegate { await view.SaveReset(this, false); };
                Clear.Click += async delegate { await view.SaveReset(this, true); };
                var content = new StackPanel();
                content.Children.Add(Title); content.Children.Add(Source); content.Children.Add(Usage); content.Children.Add(fields);
                return new Border { Tag = this, Child = content, Background = RosterTheme.Surface, BorderBrush = RosterTheme.SoftGold,
                    BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(12), Padding = new Thickness(20,15,20,15), Margin = new Thickness(0,12,0,0) };
            }

            internal void Update(BudgetAccount row, string name)
            {
                Row = row;
                bool manual = row.ResetSource == "manual";
                var effective = LocalReset(row.EffectiveReset);
                var reported = LocalReset(row.ReportedReset);
                var role = row.Role == "primary" ? "主帳號" : "副帳號";
                Title.Text = role + (name == role ? "  ·  " + row.Account.Substring(0, Math.Min(8, row.Account.Length)) : "  ·  " + name) + "  ·  每週";
                Source.Text = "生效時間  " + (effective.HasValue ? effective.Value.ToString("yyyy-MM-dd HH:mm") + (manual ? "（手動）" : "（系統）") : "尚無有效時間")
                    + (manual || !effective.HasValue ? "    系統回報  " + (reported.HasValue ? reported.Value.ToString("yyyy-MM-dd HH:mm") : "未提供") : "");
                Usage.Text = (row.Fresh ? "API 剩餘 " : "上次剩餘 ") + (row.ApiRemaining.HasValue ? row.ApiRemaining.Value.ToString("0.##") + "%" : "未知")
                    + (row.HasFiveHour == true ? "    含 5 小時額度，免用每日預留規則" : row.DailyAvailable.HasValue ?
                       String.Format("    預留 {0} 天 × 12%    今日可用 {1:0.##}%", row.ReserveDays, row.DailyAvailable) : "    資料不足，暫無每日規劃");
                Clear.IsEnabled = manual;
                if (Editing) return;
                var initial = effective ?? DateTime.Now.AddHours(1);
                Date.Text = initial.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
                Time.Text = initial.ToString("HH:mm", CultureInfo.InvariantCulture);
                Editing = false;
            }
        }

        private void RenderBudgetEditors()
        {
            var panel = Element<StackPanel>("BudgetEditors");
            if (Element<StackPanel>("BudgetPanel").Visibility != Visibility.Visible) return;
            if (!panel.Children.OfType<Border>().Select(b => ((ResetEditor)b.Tag).Row.Account).SequenceEqual(budgetAccounts.Select(a => a.Account)))
                panel.Children.Clear();
            for (int i = 0; i < budgetAccounts.Length; i++)
            {
                if (panel.Children.Count <= i) panel.Children.Add(new ResetEditor().Card(this));
                var editor = (ResetEditor)((Border)panel.Children[i]).Tag;
                var row = budgetAccounts[i];
                editor.Update(row, BudgetName(row));
            }
            var message = Element<TextBlock>("BudgetFeedback");
            if (budgetAccounts.Length == 0) message.Text = "尚未取得帳號，請更新全部額度。";
            else if (message.Text.StartsWith("尚未")) message.Text = "";
        }

        private async Task SaveReset(ResetEditor editor, bool clear)
        {
            var feedback = Element<TextBlock>("BudgetFeedback");
            if (demo) { feedback.Text = "示範資料不會儲存。"; return; }
            if (budgetBusy) { feedback.Text = "正在更新額度，請稍後再試。"; return; }
            DateTimeOffset value = default(DateTimeOffset);
            if (!clear && !TryBudgetTime(editor.Date.Text, editor.Time.Text, out value))
            { feedback.Text = "請輸入未來 7 天內的本機日期 yyyy-MM-dd 與時間 HH:mm，避開夏令時間跳過或重複的時段。"; return; }
            var row = editor.Row;
            var panel = Element<StackPanel>("BudgetEditors");
            budgetBusy = true;
            panel.IsEnabled = false;
            feedback.Text = "儲存中…";
            try
            {
                var raw = await BridgeQuotaReader.RoutingAsync("budget-reset", Json.Encode(new {
                    row.Account, row.Day, Window = "weekly", ResetAt = clear ? null : value.ToUniversalTime().ToString("o", CultureInfo.InvariantCulture)
                }), budgetLifetime.Token);
                var response = String.IsNullOrEmpty(raw) ? null : Json.Decode<BudgetActionResponse>(raw);
                var saved = response == null ? null : response.AccountState;
                if (saved == null || !response.Ok || saved.Account != row.Account || saved.Day != row.Day)
                {
                    feedback.Text = response != null && !String.IsNullOrEmpty(response.Error) ? response.Error : "無法確認儲存結果，請更新全部額度。";
                    return;
                }
                editor.Editing = false;
                if (saved.Role == row.Role)
                {
                    budgetAccounts[Array.IndexOf(budgetAccounts, row)] = saved;
                    PresentBudget();
                }
                else panel.Visibility = Visibility.Collapsed;
                feedback.Text = clear ? "已清除手動時間。" : "已儲存預計重置時間。";
                if (budgetWakeCommand == null) budgetWakeCommand = "budget-status";
            }
            catch (OperationCanceledException) { }
            catch (Exception) { feedback.Text = "無法確認儲存結果，請更新全部額度。"; }
            finally { panel.IsEnabled = true; budgetBusy = false; DrainBudgetWake(); }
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
            rule += account.Role == "primary" ? "主帳號可繼續使用。" : account.Override ? "今天已手動允許副帳號。" : "副帳號今日暫停，需使用時可在額度總覽開啟。";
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
