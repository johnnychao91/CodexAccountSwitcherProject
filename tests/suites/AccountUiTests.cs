using System;
using System.Linq;
using System.Windows.Media;
using System.Collections.Generic;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace CodexAccountSwitcher
{
    public static class AccountUiTests
    {
        private static void Check(bool condition) { if (!condition) throw new Exception("Account UI assertion failed."); }
        private static Button Button(MainView view, string name) { return (Button)view.Window.FindName(name); }
        private static void Click(MainView view, string name)
        {
            var button = Button(view, name);
            Check(button.IsEnabled);
            button.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
        }
        private static IEnumerable<Button> Buttons(DependencyObject node)
        {
            for (int i = 0; i < VisualTreeHelper.GetChildrenCount(node); i++)
            {
                var child = VisualTreeHelper.GetChild(node, i);
                if (child is Button) yield return (Button)child;
                foreach (var button in Buttons(child)) yield return button;
            }
        }

        private static void EditReset(MainView view, Button entry, bool clear)
        {
            bool submitted = false;
            view.Window.Dispatcher.BeginInvoke(new Action(delegate
            {
                var dialog = view.Window.OwnedWindows.Cast<Window>().SingleOrDefault();
                if (dialog == null) return;
                try
                {
                    var fields = ((StackPanel)dialog.Content).Children.OfType<WrapPanel>().First();
                    ((TextBox)fields.Children[0]).Text = DateTime.Today.AddDays(1).ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture);
                    ((TextBox)fields.Children[1]).Text = "13:15";
                    var submit = Buttons(dialog).Single(b => (string)b.Content == (clear ? "清除" : "儲存"));
                    if (!submit.IsEnabled) return;
                    submit.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    submitted = !dialog.IsVisible;
                }
                finally { if (dialog.IsVisible) dialog.Close(); }
            }), System.Windows.Threading.DispatcherPriority.ApplicationIdle);
            entry.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
            Check(submitted);
        }

        public static void Register(Action<string, Action> test)
        {
            test("Bridge refresh retains only matching stale windows and status", delegate
            {
                Func<string, QuotaCard> ag = id => new QuotaCard { Provider = "antigravity", Agent = "agy", Identity = id,
                    Lines = new[] { new QuotaLine { Owner = "agent:agy", Pool = "gemini", Window = "weekly", Remaining = 50 } } };
                var old = ag("first");
                var claude = new QuotaCard { Provider = "claude", Agent = "work", Note = "signed in", Lines = new QuotaLine[0] };
                var partial = ag("first");
                partial.Lines[0].Window = "five_hour";
                partial.Lines[0].Remaining = 0;
                var merged = QuotaCard.Merge(new[] { old, claude }, new[] { partial });
                Check(merged.Length == 2 && merged[1].Note.Contains("signed in") && merged[1].Uncertain);
                Check(partial.Lines.Length == 2 && partial.Lines[0].Remaining == 0 && partial.Lines[1].Stale);
                var failure = QuotaCard.Merge(merged, BridgeQuotaReader.Parse("bad"));
                Check(failure.Single(c => c.Agent == "agy").Lines.All(l => l.Stale));
                Check(failure.Single(c => c.Agent == "work").Note.Contains("signed in"));
                var changed = ag("second");
                var disabled = ag("first");
                disabled.Disabled = true;
                var logout = ag("first");
                logout.SignedOut = true;
                foreach (var next in new[] { changed, disabled, logout })
                {
                    next.Lines = new QuotaLine[0];
                    Check(QuotaCard.Merge(new[] { old }, new[] { next }).Single().Lines.Length == 0);
                }
                var bucket = ag("first");
                bucket.Lines[0].Disabled = true;
                bucket.Lines[0].Remaining = null;
                Check(!QuotaCard.Merge(new[] { old }, new[] { bucket }).Single().Lines.Single().Known);
            });
            test("Quota overview keeps saved accounts and bridge profiles separate from switching", delegate
            {
                var view = new MainView(true);
                try
                {
                    var list = (ListBox)view.Window.FindName("AccountList");
                    var selection = list.SelectedItem;
                    view.ShowQuotaPage();
                    var cards = (ItemsControl)view.Window.FindName("QuotaCards");
                    Check(cards.Items.Count == 2 && list.Items.Count == 2);
                    Check(cards.Items.Cast<QuotaCard>().All(c => c.HasAction));
                    Check(list.Items.Cast<AccountRow>().Sum(r => r.Lines.Length) == 3);
                    Check(((QuotaCard)cards.Items[1]).Lines.Count(line => line.Label.Contains("Claude 與 GPT")) == 2);
                    Check(((QuotaCard)cards.Items[1]).Lines.Count(line => line.Label.Contains("Gemini")) == 2);
                    Click(view, "UsageButton");
                    Click(view, "AccountsNav");
                    Check(ReferenceEquals(list.SelectedItem, selection));
                    Check(((Grid)view.Window.FindName("AccountsPage")).Visibility == Visibility.Visible);
                    Check(view.Window.FindName("QuotaPage") == null && view.Window.FindName("QuotaNav") == null);
                }
                finally { view.Window.Close(); }
            });
            test("Quota time buttons open a shared editor and isolate pool changes through refresh", delegate
            {
                var view = new MainView(true);
                try
                {
                    view.Window.Width = view.Window.MinWidth;
                    view.Window.ShowInTaskbar = false;
                    view.Window.Opacity = 0;
                    view.Window.Show();
                    view.ShowQuotaPage();
                    Click(view, "BudgetPlan");
                    var cards = (ItemsControl)view.Window.FindName("QuotaCards");
                    Func<Button[]> buttons = delegate {
                        view.Window.UpdateLayout();
                        return Buttons((Grid)view.Window.FindName("AccountsPage")).Where(b => b.DataContext is QuotaLine).ToArray();
                    };
                    var entries = buttons();
                    Check(entries.Length == 7 && entries.All(b => b.IsEnabled && b.ActualWidth >= b.DesiredSize.Width - b.Margin.Left));
                    Func<Button> gemini = () => buttons().Single(b => ((QuotaLine)b.DataContext).Pool == "gemini"
                        && ((QuotaLine)b.DataContext).Window == "five_hour");
                    EditReset(view, gemini(), false);
                    Click(view, "UsageButton");
                    Check(gemini().Content.ToString().StartsWith("手動") && ((QuotaLine)gemini().DataContext).Remaining == 86.3);
                    Check(buttons().Count(b => b.Content.ToString().StartsWith("手動")) == 2);
                    EditReset(view, gemini(), true);
                    Check(gemini().Content.ToString().StartsWith("系統"));
                    var panel = (StackPanel)view.Window.FindName("BudgetEditors");
                    EditReset(view, Buttons(panel).Last(), true);
                    Check(buttons().All(b => !b.Content.ToString().StartsWith("手動")));
                    EditReset(view, buttons().First(), false);
                    Check(buttons().First().Content.ToString().StartsWith("手動"));
                    Check(Buttons(panel).All(b => b.Content.ToString().StartsWith("系統")));
                }
                finally { view.Window.Close(); }
            });
            test("Weekly reset editor uses local dates and opens both demo accounts", delegate
            {
                var view = new MainView(true);
                try
                {
                    view.ShowQuotaPage();
                    Click(view, "BudgetPlan");
                    Check(((StackPanel)view.Window.FindName("BudgetEditors")).Children.Count == 2);
                    DateTimeOffset reset;
                    var tomorrow = DateTime.Today.AddDays(1);
                    Check(MainView.TryBudgetTime(tomorrow.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture), "13:15", out reset));
                    Check(reset.LocalDateTime == tomorrow.AddHours(13).AddMinutes(15));
                    Check(!MainView.TryBudgetTime("2026-02-30", "24:01", out reset));
                    Check(!MainView.TryBudgetTime("2000-01-01", "12:00", out reset));
                    Click(view, "BudgetPlan");
                    Check(((StackPanel)view.Window.FindName("BudgetPanel")).Visibility == Visibility.Collapsed);
                }
                finally { view.Window.Close(); }
            });
            test("Routing demo keeps navigation and rule edits isolated", delegate
            {
                var view = new MainView(true);
                try
                {
                    Click(view, "RoutingNav");
                    Check(((Grid)view.Window.FindName("RoutingPage")).Visibility == Visibility.Visible);
                    Check(view.Window.FindName("QuotaPage") == null && view.Window.FindName("QuotaNav") == null);
                    var flags = BindingFlags.Instance | BindingFlags.NonPublic;
                    var rules = (System.Collections.Generic.List<RoutingRule>)typeof(MainView).GetField("routingRules", flags).GetValue(view);
                    var add = (Button)typeof(MainView).GetField("routingAdd", flags).GetValue(view);
                    var save = (Button)typeof(MainView).GetField("routingSave", flags).GetValue(view);
                    var image = (ComboBox)typeof(MainView).GetField("routingImage", flags).GetValue(view);
                    Check(image.Items.Count == 2 && rules.Count == 1);
                    Check((string)image.SelectedValue == "primary:image" && image.SelectedItem.ToString() == "GPT Image (GPT)");
                    image.SelectedValue = "antigravity:image";
                    Check(image.SelectedIndex == 1 && image.SelectedItem.ToString() == "Nano (Gemini)");
                    var secondary = new RoutingOption { Id = "codex-secondary:image", Name = "副 Codex 內建生圖", Available = true };
                    Check(secondary.ToString() == "GPT Image (GPT)（副帳號）");
                    secondary.Available = false;
                    Check(secondary.ToString() == "GPT Image (GPT)（副帳號）（不可用）");
                    add.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Check(rules.Count == 2 && rules[1].Source == "antigravity:gpt");
                    save.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Check(((TextBlock)typeof(MainView).GetField("routingStatus", flags).GetValue(view)).Text.Contains("未寫入"));
                    view.ShowQuotaPage();
                    Click(view, "RoutingNav");
                    Check(rules.Count == 2);
                    Click(view, "AccountsNav");
                    Check(((Grid)view.Window.FindName("RoutingPage")).Visibility == Visibility.Collapsed);
                }
                finally { view.Window.Close(); }
            });
            test("Routing expands new rules and retains invalid drafts through refresh", delegate
            {
                var view = new MainView(true);
                try
                {
                    Click(view, "RoutingNav");
                    var flags = BindingFlags.Instance | BindingFlags.NonPublic;
                    Func<string, object> field = name => typeof(MainView).GetField(name, flags).GetValue(view);
                    var rules = (System.Collections.Generic.List<RoutingRule>)field("routingRules");
                    var expanded = (System.Collections.Generic.HashSet<RoutingRule>)field("expandedRules");
                    var boxes = (System.Collections.Generic.Dictionary<RoutingRule, TextBox>)field("percentBoxes");
                    Check(expanded.Count == 0);
                    ((Button)field("routingAdd")).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    var draft = rules.Last();
                    Check(expanded.SetEquals(new[] { draft }));
                    boxes[draft].Text = "101";
                    Click(view, "RoutingRefresh");
                    Check(boxes[draft].Text == "101" && expanded.Contains(draft));
                    Click(view, "RoutingSave");
                    Check(((TextBlock)field("routingStatus")).Text.Contains("0 至 100"));
                    boxes[draft].Text = "12.5";
                    Click(view, "RoutingSave");
                    Check(draft.Percent == 12.5 && ((TextBlock)field("routingStatus")).Text.Contains("未寫入"));
                    var models = (StackPanel)field("modelList");
                    Check(models.Visibility == Visibility.Collapsed && models.Children.Count == 4);
                    ((Button)field("showModels")).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Check(models.Visibility == Visibility.Visible);
                }
                finally { view.Window.Close(); }
            });
            test("Routing profile selectors use saved names, swap accounts, and reject duplicate automatic roles", delegate
            {
                var view = new MainView(true);
                try
                {
                    Click(view, "ProfileRolesButton");
                    var flags = BindingFlags.Instance | BindingFlags.NonPublic;
                    var first = (ComboBox)typeof(MainView).GetField("routingPrimary", flags).GetValue(view);
                    var second = (ComboBox)typeof(MainView).GetField("routingSecondary", flags).GetValue(view);
                    var list = (ListBox)view.Window.FindName("AccountList");
                    var a = ((AccountRow)list.Items[0]).Account; var b = ((AccountRow)list.Items[1]).Account;
                    Check(first.Items.Cast<RoutingOption>().Any(o => o.Id == a.Id && o.Name.Contains(a.DisplayName)));
                    first.SelectedValue = a.Id; second.SelectedValue = b.Id;
                    first.SelectedValue = b.Id;
                    Check((string)first.SelectedValue == b.Id && (string)second.SelectedValue == a.Id);
                    var data = (RoutingResponse)typeof(MainView).GetField("routingData", flags).GetValue(view);
                    data.EffectivePrimary = a.Id; data.EffectiveSecondary = a.Id;
                    first.SelectedValue = ""; second.SelectedValue = "";
                    var save = (Button)typeof(MainView).GetField("routingSave", flags).GetValue(view);
                    save.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Check(((TextBlock)typeof(MainView).GetField("routingStatus", flags).GetValue(view)).Text.Contains("不能使用相同帳號"));
                }
                finally { view.Window.Close(); }
            });
            test("Quota transport distinguishes an absent limit from an exhausted limit", delegate
            {
                Func<double, string> payload = value => Json.Encode(new[] { new { Name = "Test", Source = "Agent",
                    Lines = new[] { new { Label = "A", Remaining = (double?)value }, new { Label = "B", Remaining = (double?)null } } } });
                var parsed = BridgeQuotaReader.Parse(payload(0)).Single();
                Check(parsed.Lines[0].Known && parsed.Lines[0].Percent == "0%");
                Check(!parsed.Lines[1].Known && parsed.Lines[1].Percent == "未提供");
                Check(BridgeQuotaReader.Parse(payload(110)).Single().Lines.Length == 0);
                Check(BridgeQuotaReader.Parse("invalid private sentinel").Single().Note.IndexOf("sentinel") < 0);
            });
            test("The Roster title bar uses app colors and preserves caption and resize hit regions", delegate
            {
                var view = new MainView(true);
                try
                {
                    var chrome = System.Windows.Shell.WindowChrome.GetWindowChrome(view.Window);
                    var bar = (Border)view.Window.FindName("RosterTitleBar");
                    Check(ReferenceEquals(bar.Background, RosterTheme.Mist));
                    Check(ReferenceEquals(bar.BorderBrush, RosterTheme.SoftGold));
                    Check(chrome.CornerRadius.TopLeft == 10 && chrome.CaptionHeight > 0 && chrome.ResizeBorderThickness.Top > 0);
                    Check(chrome.GlassFrameThickness == new Thickness(0) && !chrome.UseAeroCaptionButtons);
                    Check(((TextBlock)view.Window.FindName("RosterVersion")).Text == "v" + RosterUpdate.Current);
                    if (RosterUpdate.PublicKey == null)
                    {
                        Click(view, "CheckUpdateButton");
                        Check(((TextBlock)view.Window.FindName("UpdateStatus")).Text.Contains("公鑰"));
                    }
                    foreach (string name in new[] { "CheckUpdateButton", "CaptionMinimizeButton", "CaptionMaximizeButton", "CaptionCloseButton" })
                    {
                        var button = Button(view, name);
                        Check(button.Focusable && System.Windows.Shell.WindowChrome.GetIsHitTestVisibleInChrome(button));
                        Check(!String.IsNullOrEmpty(System.Windows.Automation.AutomationProperties.GetName(button)));
                    }
                }
                finally { view.Window.Close(); }
            });
            test("Brand artwork has an unframed sidebar logo and a native window icon", delegate
            {
                var view = new MainView(true);
                try
                {
                    var logo = (Image)view.Window.FindName("RosterLogo");
                    var icon = (System.Windows.Media.Imaging.BitmapSource)view.Window.Icon;
                    Check(logo.Source.Width > logo.Width && logo.Width >= 128);
                    Check(LogicalTreeHelper.GetParent(logo) is StackPanel && view.Window.FindName("RosterHeaderIcon") == null);
                    Check(icon.PixelWidth == 32);
                    Check(ReferenceEquals(view.Window.Background, RosterTheme.Cream));
                    Check(ReferenceEquals(Button(view, "AddButton").Background, RosterTheme.Primary));
                    new System.Windows.Interop.WindowInteropHelper(view.Window).EnsureHandle();
                    var dialog = (Window)typeof(MainView).GetMethod("CreateThemedDialog", BindingFlags.Instance | BindingFlags.NonPublic)
                        .Invoke(view, new object[] { "Preview", 430.0 });
                    try { Check(ReferenceEquals(dialog.Icon, icon) && ReferenceEquals(dialog.Background, RosterTheme.Cream)); }
                    finally { dialog.Close(); }
                }
                finally { view.Window.Close(); }
            });
            test("Roster consolidates updates and keeps advanced controls collapsed by default", delegate
            {
                var view = new MainView(true);
                try
                {
                    var advanced = (Expander)view.Window.FindName("AdvancedOptions");
                    Check(!advanced.IsExpanded);
                    Check(view.Window.FindName("StopCodexButton") == null && view.Window.FindName("RefreshButton") == null);
                    Check(Button(view, "UsageButton").IsEnabled && Button(view, "OpenAppButton") != null);
                    Check(Button(view, "DesktopControlButton").Content.ToString() == "桌面控制…");
                    advanced.IsExpanded = true;
                    Check(Button(view, "ContinueDesktopButton") != null && Button(view, "IntegrationButton") != null);
                }
                finally { view.Window.Close(); }
            });
            test("Automatic continuation button toggles its preference without sending or changing the selected account", delegate
            {
                var view = new MainView(true);
                try
                {
                    var list = (ListBox)view.Window.FindName("AccountList");
                    var selected = list.SelectedItem;
                    string auth = ((AccountRow)selected).Account.Auth;
                    Check(Button(view, "ContinueDesktopButton").Content.ToString() == "關閉自動續跑");
                    Click(view, "ContinueDesktopButton");
                    Check(Button(view, "ContinueDesktopButton").Content.ToString() == "開啟自動續跑");
                    Check(((TextBlock)view.Window.FindName("ContinuationModeText")).Text == "自動續跑：已關閉");
                    Click(view, "ContinueDesktopButton");
                    Check(Button(view, "ContinueDesktopButton").Content.ToString() == "關閉自動續跑");
                    Check(((TextBlock)view.Window.FindName("ContinuationModeText")).Text.Contains("版本尚未確認"));
                    Check(ReferenceEquals(selected, list.SelectedItem) && ((AccountRow)selected).Account.Auth == auth);
                }
                finally { view.Window.Close(); }
            });
            test("Desktop startup failure preserves the active monitor and saved preference", delegate
            {
                var view = new MainView(false);
                var flags = BindingFlags.Instance | BindingFlags.NonPublic;
                string root = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "roster-monitor-" + Guid.NewGuid().ToString("N"));
                try
                {
                    var vault = new Vault(root);
                    vault.Data.AutoMonitorEnabled = true;
                    vault.Save();
                    int cancelledQuotaWaits = 0;
                    var monitor = new AutoSwitchController(new AutoSwitchHost
                    {
                        ReadCurrent = () => null, ReadAccounts = () => vault.Data.Accounts,
                        QueryUsage = (account, token) => Task.FromResult<AccountUsage>(null),
                        WaitForRuntimeExit = token => Task.FromResult(0), ConfirmRuntimeQuiet = token => Task.FromResult(0),
                        PrepareApply = (account, expected, token) => Task.FromResult<Action>(() => { }), Launch = () => Task.FromResult(0),
                        CancelQuotaWait = () => { cancelledQuotaWaits++; return Task.FromResult(0); }
                    });
                    typeof(MainView).GetField("vault", flags).SetValue(view, vault);
                    typeof(MainView).GetField("automatic", flags).SetValue(view, monitor);
                    typeof(MainView).GetField("monitorRequested", flags).SetValue(view, true);
                    typeof(MainView).GetMethod("SetMonitorCheck", flags).Invoke(view, new object[] { true });
                    var timer = (System.Windows.Threading.DispatcherTimer)typeof(MainView).GetField("monitorTimer", flags).GetValue(view);
                    timer.Start();
                    monitor.Enable();

                    Func<Task> attempt = () => { throw new UserError("Synthetic desktop startup failure."); };
                    var operation = (Task)typeof(MainView).GetMethod("RunManual", flags).Invoke(view, new object[] { attempt, true });
                    operation.GetAwaiter().GetResult();

                    Check(monitor.Enabled && timer.IsEnabled && cancelledQuotaWaits == 0);
                    Check(((CheckBox)view.Window.FindName("MonitorCheck")).IsChecked == true);
                    Check(new Vault(root).Data.AutoMonitorEnabled);
                }
                finally
                {
                    view.Window.Close();
                    if (System.IO.Directory.Exists(root)) System.IO.Directory.Delete(root, true);
                }
            });
            test("Automatic continuation badge distinguishes an enabled preference from an unsupported version and busy operations", delegate
            {
                var view = new MainView(true);
                try
                {
                    var flags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
                    var support = typeof(MainView).GetField("continuationSupport", flags);
                    var enabled = typeof(MainView).GetProperty("DesktopContinuationEnabled", flags);
                    var update = typeof(MainView).GetMethod("UpdateButtons", flags);
                    string fixture = System.IO.Path.Combine(System.IO.Path.GetTempPath(), Guid.NewGuid().ToString("N"));
                    typeof(MainView).GetField("runtimes", flags).SetValue(view, new RuntimeCoordinator(fixture, fixture));
                    Check(!(bool)enabled.GetValue(view, null));
                    support.SetValue(view, DesktopContinuationSupport.Supported);
                    Check((bool)enabled.GetValue(view, null));
                    support.SetValue(view, DesktopContinuationSupport.LocalWorkOnly);
                    Check(!(bool)enabled.GetValue(view, null));
                    update.Invoke(view, null);
                    Check(((TextBlock)view.Window.FindName("ContinuationModeText")).Text.Contains("暫不支援桌面續跑"));
                    var detail = (TextBlock)view.Window.FindName("ContinuationStatusText");
                    Check(detail.Visibility == Visibility.Collapsed);
                    typeof(MainView).GetField("monitorRequested", flags).SetValue(view, true);
                    update.Invoke(view, null);
                    Check(detail.Visibility == Visibility.Visible && detail.Text.Contains("手動續跑"));
                    Check(Button(view, "ContinueDesktopButton").Content.ToString() == "關閉自動續跑");
                    support.SetValue(view, DesktopContinuationSupport.Unverified);
                    Check(!(bool)enabled.GetValue(view, null));
                    update.Invoke(view, null);
                    Check(((TextBlock)view.Window.FindName("ContinuationModeText")).Text.Contains("版本未通過驗證，暫不執行"));
                    Check(((TextBlock)view.Window.FindName("ContinuationStatusText")).Visibility == Visibility.Collapsed);
                    typeof(MainView).GetField("busy", flags).SetValue(view, true);
                    update.Invoke(view, null);
                    Check(!Button(view, "ContinueDesktopButton").IsEnabled);
                    typeof(MainView).GetField("busy", flags).SetValue(view, false);
                }
                finally { view.Window.Close(); }
            });
            test("Automatic continuation on and off preferences survive reopening the encrypted vault", delegate
            {
                string root = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "CodexAccountSwitcher-continue-toggle-" + Guid.NewGuid().ToString("N"));
                try
                {
                    var vault = new Vault(root);
                    vault.Data.AutoContinueDesktop = false; vault.Save();
                    vault = new Vault(root); Check(vault.Data.AutoContinueDesktop == false);
                    vault.Data.AutoContinueDesktop = true; vault.Save();
                    Check(new Vault(root).Data.AutoContinueDesktop == true);
                }
                finally
                {
                    Check(System.IO.Path.GetDirectoryName(root).TrimEnd('\\') == System.IO.Path.GetTempPath().TrimEnd('\\'));
                    ManagedBridge.EnsureNoReparsePoint(root); if (System.IO.Directory.Exists(root)) System.IO.Directory.Delete(root, true);
                }
            });
            test("Account order buttons preserve selection, usage snapshots, and boundary states", delegate
            {
                var view = new MainView(true);
                try
                {
                    var list = (ListBox)view.Window.FindName("AccountList");
                    var selected = (AccountRow)list.SelectedItem;
                    var usage = selected.Usage;
                    string auth = selected.Account.Auth;
                    Check(list.SelectedIndex == 1 && Button(view, "MoveUpButton").IsEnabled && !Button(view, "MoveDownButton").IsEnabled);
                    Click(view, "MoveUpButton");
                    Check(list.SelectedIndex == 0 && ReferenceEquals(list.SelectedItem, selected));
                    Check(ReferenceEquals(selected.Usage, usage) && selected.Account.Auth == auth);
                    Check(selected.Priority == 1 && ((AccountRow)list.Items[1]).Priority == 2);
                    Check(!Button(view, "MoveUpButton").IsEnabled && Button(view, "MoveDownButton").IsEnabled);
                    Click(view, "UsageButton");
                    Check(ReferenceEquals(list.Items[0], selected));
                    Click(view, "MoveDownButton");
                    Check(list.SelectedIndex == 1 && selected.Priority == 2);
                }
                finally { view.Window.Close(); }
            });
            test("Priority selection accepts weekly-only accounts and changes only selection", delegate
            {
                var view = new MainView(true);
                try
                {
                    var list = (ListBox)view.Window.FindName("AccountList");
                    var first = (AccountRow)list.Items[0];
                    var weeklyOnly = (AccountRow)list.Items[1];
                    string currentName = ((TextBlock)view.Window.FindName("CurrentName")).Text;
                    first.SetUsage(new AccountUsage { Weekly = new UsageWindow { RemainingPercent = 0 }, FetchedAt = DateTimeOffset.UtcNow });
                    list.SelectedIndex = 0;
                    Click(view, "SelectPriorityButton");
                    Check(ReferenceEquals(list.SelectedItem, weeklyOnly));
                    Check(weeklyOnly.Availability == UsageAvailability.Available && weeklyOnly.FiveHourText == "未提供");
                    Check(((TextBlock)view.Window.FindName("CurrentName")).Text == currentName);
                    Check(ReferenceEquals(list.Items[0], first) && first.Priority == 1);
                    first.SetUsage(new AccountUsage { Weekly = new UsageWindow { RemainingPercent = 50 }, FetchedAt = DateTimeOffset.UtcNow });
                    Click(view, "SelectPriorityButton");
                    Check(ReferenceEquals(list.SelectedItem, first));
                }
                finally { view.Window.Close(); }
            });
            test("Priority button rechecks expired or failed snapshots at click time", delegate
            {
                var view = new MainView(true);
                try
                {
                    var list = (ListBox)view.Window.FindName("AccountList");
                    var first = (AccountRow)list.Items[0];
                    var second = (AccountRow)list.Items[1];
                    first.Usage.FetchedAt = DateTimeOffset.UtcNow.AddMinutes(-2);
                    second.UsageFailed("Synthetic failure");
                    var before = list.SelectedItem;
                    Click(view, "SelectPriorityButton");
                    Check(ReferenceEquals(before, list.SelectedItem));
                    Check(!Button(view, "SelectPriorityButton").IsEnabled);
                    Check(first.Availability == UsageAvailability.Unknown && second.Availability == UsageAvailability.Unknown);
                }
                finally { view.Window.Close(); }
            });
            test("Usage badges distinguish querying, exhausted, missing, and stale snapshots", delegate
            {
                var row = new AccountRow();
                Check(row.Availability == UsageAvailability.Unknown);
                row.SetUsage(new AccountUsage { Weekly = new UsageWindow { RemainingPercent = 0 }, FetchedAt = DateTimeOffset.UtcNow });
                Check(row.Availability == UsageAvailability.Exhausted);
                row.BeginUsage();
                Check(row.IsUsageRefreshing && row.Availability == UsageAvailability.Unknown);
                row.SetUsage(new AccountUsage { Weekly = new UsageWindow { RemainingPercent = 25 }, FetchedAt = DateTimeOffset.UtcNow });
                Check(!row.IsUsageRefreshing && row.Availability == UsageAvailability.Available);
                row.Usage.FetchedAt = DateTimeOffset.UtcNow.AddMinutes(-2);
                Check(row.Availability == UsageAvailability.Unknown);
                row.UsageFailed("Synthetic cancellation");
                Check(row.Usage == null && !row.IsUsageRefreshing);
            });
            test("Daily budget alert stays inert in demo mode and recognizes only an active synthetic pause", delegate
            {
                var view = new MainView(true);
                try
                {
                    var status = (TextBlock)view.Window.FindName("BudgetStatus");
                    var allow = Button(view, "BudgetAllow");
                    Check(status.Text == "預算狀態僅在實際使用時顯示。");
                    Check(allow.Visibility == Visibility.Collapsed);

                    var flags = BindingFlags.Instance | BindingFlags.NonPublic;
                    var budgetAccounts = typeof(MainView).GetField("budgetAccounts", flags);
                    string today = "2026-12-11";
                    typeof(MainView).GetField("budgetActiveDay", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(view, today);
                    budgetAccounts.SetValue(view, new[]
                    {
                        new BudgetAccount { Account = "synthetic-secondary", Role = "secondary", Day = today, Paused = true },
                        new BudgetAccount { Account = "synthetic-override", Role = "secondary", Day = today, Paused = true, Override = true },
                        new BudgetAccount { Account = "synthetic-yesterday", Role = "secondary", Day = "2026-12-10", Paused = true }
                    });
                    var isPaused = typeof(MainView).GetMethod("IsBudgetSecondaryPaused", flags);
                    Check((bool)isPaused.Invoke(view, new object[] { "synthetic-secondary" }));
                    Check(!(bool)isPaused.Invoke(view, new object[] { "synthetic-override" }));
                    Check(!(bool)isPaused.Invoke(view, new object[] { "synthetic-yesterday" }));
                }
                finally { view.Window.Close(); }
            });
        }
    }
}
