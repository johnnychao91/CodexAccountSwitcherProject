using System;
using System.Linq;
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
                    Element<TextBlock>("BudgetStatus").Text = "無法取得每日預算狀態。";
                    Element<Button>("BudgetAllow").Visibility = Visibility.Collapsed;
                    return;
                }
                budgetActiveDay = response.Day;
                budgetAccounts = response.Accounts.Where(a => a != null && a.Day == budgetActiveDay).ToArray();
                var secondary = budgetAccounts.FirstOrDefault(a => a.Role == "secondary");
                Element<TextBlock>("BudgetStatus").Text = secondary == null ? "尚無副帳號預算狀態。" :
                    BudgetName(secondary) + (secondary.Override ? "：今天已允許使用。" : secondary.Paused ? "：已達每日預算門檻，暫停使用。" : "：目前未因每日預算暫停。");
                Element<Button>("BudgetAllow").Visibility = secondary != null && secondary.Paused && !secondary.Override ? Visibility.Visible : Visibility.Collapsed;
                if (budgetDialog != null && (budgetDialogAccount.Day != budgetActiveDay || !budgetAccounts.Any(a => a.Account == budgetDialogAccount.Account && a.Day == budgetDialogAccount.Day && a.Warn && !a.Acknowledged))) budgetDialog.Close();
                if (budgetDialog == null)
                {
                    var warning = budgetAccounts.FirstOrDefault(a => a.Warn && !a.Acknowledged);
                    if (warning != null) ShowBudgetWarning(warning);
                }
            }
            catch (OperationCanceledException) { }
            catch (Exception) { if (!budgetLifetime.IsCancellationRequested) { Element<Button>("BudgetAllow").Visibility = Visibility.Collapsed; Element<TextBlock>("BudgetStatus").Text = "無法取得每日預算狀態。"; } }
            finally { budgetBusy = false; DrainBudgetWake(); }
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
