using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace CodexAccountSwitcher
{
    public sealed class RoutingOption
    {
        public string Id { get; set; }
        public string Name { get; set; }
        public bool Available { get; set; }
        public bool TargetOnly { get; set; }
        public bool CanLogin { get; set; }
        public string Note { get; set; }
        internal const string GptImage = "GPT Image (GPT)";
        internal const string Nano = "Nano (Gemini)";

        public override string ToString()
        {
            // Both the dropdown and the selected item use this text. Keep Name for model details.
            string label = Name ?? Id;
            switch (Id)
            {
                case "primary:image": label = GptImage; break;
                case "codex-secondary:image": label = GptImage + "（副帳號）"; break;
                case "antigravity:image": label = Nano; break;
            }
            return label + (Available ? "" : "（不可用）");
        }
    }
    public sealed class RoutingRule
    {
        public bool Enabled { get; set; }
        public string Source { get; set; }
        public string Window { get; set; }
        public string TaskFit { get; set; }
        public string Operator { get; set; }
        public double Percent { get; set; }
        public string Target { get; set; }
    }
    public sealed class RoutingSettings
    {
        public string Image { get; set; }
        public string PrimaryProfile { get; set; }
        public string SecondaryProfile { get; set; }
        public RoutingRule[] Rules { get; set; }
    }
    public sealed class RoutingResponse
    {
        public RoutingOption[] Profiles { get; set; }
        public string EffectivePrimary { get; set; }
        public string EffectiveSecondary { get; set; }
        public RoutingOption[] ImageOptions { get; set; }
        public RoutingOption[] Sources { get; set; }
        public RoutingSettings Settings { get; set; }
        public string Decision { get; set; }
        public string Error { get; set; }
    }
    public sealed partial class MainView
    {
        private RoutingResponse routingData;
        private readonly List<RoutingRule> routingRules = new List<RoutingRule>();
        private StackPanel routingRows;
        private ComboBox routingImage, routingPrimary, routingSecondary;
        private bool routingProfileChanging;
        private string previousPrimary, previousSecondary;
        private TextBlock routingStatus, routingDecision, claudeState;
        private StackPanel modelList;
        private Button refreshRouting, showModels;
        private readonly HashSet<RoutingRule> expandedRules = new HashSet<RoutingRule>();
        private readonly Dictionary<RoutingRule, string> invalidPercent = new Dictionary<RoutingRule, string>();
        private readonly Dictionary<RoutingRule, TextBox> percentBoxes = new Dictionary<RoutingRule, TextBox>();
        private Button routingSave, routingAdd, addClaude, loginClaude;
        private bool routingBusy, routingDirty;

        private void MarkRoutingChanged()
        {
            if (routingBusy || routingData == null || demo) return;
            routingDirty = true;
            routingStatus.Text = "有尚未儲存的變更";
        }

        private static TextBlock Caption(string text, double size = 13, bool bold = false)
        {
            return new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap, FontSize = size,
                FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
                Foreground = bold ? RosterTheme.Ink : RosterTheme.Muted, VerticalAlignment = VerticalAlignment.Center };
        }

        private static Border RoutingCard(UIElement content)
        {
            return new Border { Child = content, Background = RosterTheme.Surface, BorderBrush = RosterTheme.SoftGold,
                BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(12),
                Padding = new Thickness(18, 15, 18, 15), Margin = new Thickness(0, 0, 0, 10) };
        }

        private static StackPanel Field(string label, FrameworkElement input)
        {
            var field = new StackPanel();
            field.Children.Add(Caption(label, 13, true));
            input.Margin = new Thickness(0, 6, 0, 0);
            System.Windows.Automation.AutomationProperties.SetName(input, label);
            field.Children.Add(input);
            return field;
        }

        // Keep both controls alive across width changes so selection and keyboard focus survive.
        private static Grid Pair(FrameworkElement left, FrameworkElement right, double breakpoint = 570)
        {
            var grid = new Grid();
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.ColumnDefinitions.Add(new ColumnDefinition());
            grid.ColumnDefinitions.Add(new ColumnDefinition());
            grid.Children.Add(left);
            grid.Children.Add(right);
            Action<bool> arrange = wide => {
                Grid.SetColumnSpan(left, wide ? 1 : 2);
                Grid.SetColumnSpan(right, wide ? 1 : 2);
                Grid.SetRow(right, wide ? 0 : 1);
                Grid.SetColumn(right, wide ? 1 : 0);
                left.Margin = new Thickness(0, 0, wide ? 8 : 0, wide ? 0 : 12);
                right.Margin = new Thickness(wide ? 8 : 0, 0, 0, 0);
            };
            arrange(false);
            grid.SizeChanged += (sender, e) => { if (e.WidthChanged) arrange(e.NewSize.Width >= breakpoint); };
            return grid;
        }

        private static DockPanel WithAction(FrameworkElement label, FrameworkElement action)
        {
            var row = new DockPanel();
            DockPanel.SetDock(action, Dock.Right);
            row.Children.Add(action);
            row.Children.Add(label);
            return row;
        }

        private void InitializeRoutingPage()
        {
            Click("RoutingNav", delegate { ShowRoutingPage(); });
            Click("ProfileRolesButton", delegate { ShowRoutingPage(); });
            routingStatus = Element<TextBlock>("RoutingStatus");
            routingSave = Element<Button>("RoutingSave");
            routingSave.Click += async delegate { await SaveRouting(); };
            refreshRouting = Element<Button>("RoutingRefresh");
            refreshRouting.Click += async delegate { if (!routingBusy) await LoadRouting(true); };
            var panel = Element<StackPanel>("RoutingContent");
            var defaults = new StackPanel();
            panel.Children.Add(RoutingCard(defaults));
            defaults.Children.Add(Caption("Codex 帳號", 17, true));
            var hint = Caption("只影響新分派的工作，不會切換桌面登入。");
            hint.Margin = new Thickness(0, 4, 0, 13);
            defaults.Children.Add(hint);
            routingPrimary = new ComboBox { SelectedValuePath = "Id" };
            routingSecondary = new ComboBox { SelectedValuePath = "Id" };
            defaults.Children.Add(Pair(Field("主 Codex", routingPrimary), Field("副 Codex", routingSecondary)));
            routingPrimary.SelectionChanged += delegate { RoutingProfileChanged(true); };
            routingSecondary.SelectionChanged += delegate { RoutingProfileChanged(false); };
            routingImage = new ComboBox { ToolTip = "單次指定的圖片模型優先" };
            routingImage.SelectionChanged += delegate { MarkRoutingChanged(); };
            var image = Field("預設圖片模型", routingImage);
            image.Margin = new Thickness(0, 14, 0, 0);
            defaults.Children.Add(image);

            var claude = new StackPanel();
            claude.Children.Add(Caption("獨立 Claude Code", 15, true));
            claudeState = Caption("");
            claudeState.Margin = new Thickness(0, 4, 0, 0);
            claude.Children.Add(claudeState);
            var actions = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            addClaude = new Button { Content = "加入代理", Visibility = Visibility.Collapsed };
            addClaude.Click += async delegate {
                if (demo || routingBusy) return;
                addClaude.IsEnabled = false;
                try {
                    var result = await BridgeQuotaReader.RoutingAsync("add-agent claude claude", null, CancellationToken.None);
                    if (String.IsNullOrEmpty(result)) { routingStatus.Text = "加入失敗，請檢查 agents.toml 的 claude ID"; return; }
                    addClaude.Visibility = Visibility.Collapsed;
                    await LoadRouting(true);
                } finally { addClaude.IsEnabled = true; }
            };
            actions.Children.Add(addClaude);
            loginClaude = new Button { Content = "官方登入", Visibility = Visibility.Collapsed,
                ToolTip = "開啟 Claude Code 官方登入。CLI 與桌面版的登入狀態可能不同。" };
            loginClaude.Click += async delegate {
                if (demo || routingBusy) return;
                loginClaude.IsEnabled = false;
                loginClaude.Content = "請在終端機完成登入…";
                try {
                    var result = await BridgeQuotaReader.RoutingAsync("auth claude --provider claude", null, CancellationToken.None);
                    if (String.IsNullOrEmpty(result)) { loginClaude.Content = "登入未完成，按此重試"; return; }
                    loginClaude.Content = "官方登入";
                    await LoadRouting(true);
                } finally { loginClaude.IsEnabled = true; }
            };
            actions.Children.Add(loginClaude);
            panel.Children.Add(RoutingCard(WithAction(claude, actions)));

            var section = new StackPanel { Margin = new Thickness(0, 10, 0, 12) };
            section.Children.Add(Caption("文字分派規則", 18, true));
            var guidance = Caption("由上而下比對，未符合時交由主 Codex。");
            guidance.Margin = new Thickness(0, 4, 0, 0);
            section.Children.Add(guidance);
            routingAdd = new Button { Content = "＋ 新增規則", VerticalAlignment = VerticalAlignment.Center,
                Background = RosterTheme.Mist, Foreground = RosterTheme.Primary, BorderBrush = RosterTheme.Lavender };
            routingAdd.Click += delegate {
                var source = routingData.Sources.FirstOrDefault(o => o.Id == "antigravity:gpt") ??
                    routingData.Sources.FirstOrDefault(o => !o.TargetOnly);
                if (source == null || routingRules.Count >= 32) return;
                var rule = new RoutingRule { Enabled = true, Source = source.Id, Window = "minimum", Operator = ">", Percent = 0, Target = source.Id };
                routingRules.Add(rule);
                MarkRoutingChanged();
                expandedRules.Add(rule);
                RenderRoutingRules(rule);
            };
            panel.Children.Add(WithAction(section, routingAdd));
            var models = new StackPanel();
            showModels = new Button { HorizontalAlignment = HorizontalAlignment.Left, Padding = new Thickness(8, 5, 8, 5) };
            modelList = new StackPanel { Visibility = Visibility.Collapsed };
            showModels.Click += delegate {
                modelList.Visibility = modelList.Visibility == Visibility.Visible ? Visibility.Collapsed : Visibility.Visible;
                UpdateModelLabel();
            };
            routingDecision = Caption("");
            routingDecision.Margin = new Thickness(0, 0, 12, 0);
            models.Children.Add(WithAction(routingDecision, showModels));
            models.Children.Add(modelList);
            var summary = RoutingCard(models);
            summary.Padding = new Thickness(16, 10, 16, 10);
            panel.Children.Add(summary);
            routingRows = new StackPanel();
            panel.Children.Add(routingRows);
            routingSave.IsEnabled = routingAdd.IsEnabled = false;
        }

        private void UpdateModelLabel()
        {
            showModels.Content = "模型狀態與額度  " + modelList.Children.Count + (modelList.Visibility == Visibility.Visible ? "  ▴" : "  ▾");
        }

        private void BindModels(RoutingResponse data)
        {
            var cli = data.Sources.Where(o => o.TargetOnly && o.Id.StartsWith("claude:", StringComparison.Ordinal)).ToArray();
            claudeState.Text = (cli.Length == 0 ? "尚未加入" : cli.Any(o => o.Available) ? "可用" : "無法使用") +
                "  ·  僅接收文字與指定檔案，與 Antigravity 分開計算。";
            modelList.Children.Clear();
            foreach (var option in data.Sources.Concat(data.ImageOptions))
            {
                var note = option.Note ?? "";
                // The routing CLI currently appends the minimum to the localized note.
                const string marker = "最低剩餘 ";
                int at = note.LastIndexOf(marker, StringComparison.Ordinal);
                string quota = at < 0 ? "" : note.Substring(at);
                string detail = at < 0 ? note : note.Substring(0, at).Trim();
                var info = new StackPanel();
                var name = Caption((option.Name ?? option.Id) + (option.TargetOnly ? "（僅限目標）" : ""), 14, true);
                var state = Caption((option.Available ? "可用" : "不可用") + (quota == "" ? "" : "   ·   " + quota));
                state.Foreground = option.Available ? RosterTheme.Primary : RosterTheme.Warning;
                var row = Pair(name, state, 510);
                var toggle = new Button { Content = "詳情", Padding = new Thickness(7, 4, 7, 4), VerticalAlignment = VerticalAlignment.Center };
                info.Children.Add(WithAction(row, toggle));
                if (detail.Length == 0) toggle.Visibility = Visibility.Hidden;
                if (detail.Length > 0)
                {
                    var explanation = Caption(detail);
                    explanation.Visibility = Visibility.Collapsed;
                    explanation.Margin = new Thickness(0, 5, 0, 0);
                    toggle.Click += delegate {
                        bool open = explanation.Visibility == Visibility.Visible;
                        explanation.Visibility = open ? Visibility.Collapsed : Visibility.Visible;
                        toggle.Content = open ? "詳情" : "收合";
                    };
                    info.Children.Add(explanation);
                }
                modelList.Children.Add(new Border { Child = info, BorderThickness = new Thickness(0, 1, 0, 0),
                    BorderBrush = RosterTheme.SoftGold, Margin = new Thickness(0, 10, 0, 0), Padding = new Thickness(0, 10, 0, 0) });
            }
            UpdateModelLabel();
        }

        internal async void ShowRoutingPage()
        {
            StopQuotaPage();
            Element<Grid>("AccountsPage").Visibility = Visibility.Collapsed;
            Element<Grid>("QuotaPage").Visibility = Visibility.Collapsed;
            Element<Grid>("RoutingPage").Visibility = Visibility.Visible;
            foreach (string name in new[] { "AccountsNav", "QuotaNav", "RoutingNav" })
            {
                var b = Element<Button>(name); bool selected = name == "RoutingNav";
                b.Background = selected ? RosterTheme.Primary : Brushes.Transparent;
                b.Foreground = selected ? Brushes.White : RosterTheme.Ink;
            }
            if (!routingBusy) await LoadRouting(routingData != null);
        }

        private static RoutingResponse DemoRouting()
        {
            return new RoutingResponse { ImageOptions = new[] { new RoutingOption { Id = "primary:image", Name = RoutingOption.GptImage, Available = true }, new RoutingOption { Id = "antigravity:image", Name = RoutingOption.Nano, Available = true } },
                Sources = new[] { new RoutingOption { Id = "antigravity:gpt", Name = "Antigravity GPT", Available = false, Note = "共用額度剩餘 100%，目前模型清單沒有可指定的 GPT。" }, new RoutingOption { Id = "primary:gpt", Name = "主 Codex", Available = true } },
                Settings = new RoutingSettings { Image = "primary:image", Rules = new[] { new RoutingRule { Enabled = true, Source = "antigravity:gpt", Window = "minimum", Operator = ">", Percent = 0, Target = "antigravity:gpt" } } }, Decision = "第 1 條目標不可用，由主 Codex 處理（示範資料）" };
        }
        private void BindRouting(RoutingResponse data)
        {
            routingData = data;
            addClaude.Visibility = demo || data.Sources.Any(o => o.TargetOnly && o.Id.StartsWith("claude:", StringComparison.Ordinal)) ? Visibility.Collapsed : Visibility.Visible;
            loginClaude.Visibility = !demo && data.Sources.Any(o => o.TargetOnly && o.Id == "claude:sonnet" && o.CanLogin)
                ? Visibility.Visible : Visibility.Collapsed;
            routingProfileChanging = true; routingPrimary.SelectedIndex = -1; routingSecondary.SelectedIndex = -1; routingProfileChanging = false;
            BindRoutingProfiles(data);
            routingRules.Clear();
            routingRules.AddRange(data.Settings.Rules);
            routingImage.ItemsSource = data.ImageOptions;
            routingImage.SelectedValuePath = "Id";
            routingImage.SelectedValue = data.Settings.Image;
            BindModels(data);
            routingDecision.Text = "目前分派（已儲存）　" + (data.Decision ?? "尚無結果");
            expandedRules.RemoveWhere(rule => !routingRules.Contains(rule));
            RenderRoutingRules();
        }
        private RoutingOption[] BuildRoutingProfiles(RoutingResponse data)
        {
            var supplied = (data.Profiles ?? new RoutingOption[0]).ToList();
            var rows = List.Items.Cast<AccountRow>().Where(r => r.Account != null && !r.Account.PendingLogin).ToList();
            var pending = List.Items.Cast<AccountRow>().Where(r => r.Account != null && r.Account.PendingLogin).Select(r => r.Account.Id).ToArray();
            var result = new List<RoutingOption>();
            foreach (var row in rows)
            {
                var profile = supplied.FirstOrDefault(p => String.Equals(p.Id, row.Account.Id, StringComparison.OrdinalIgnoreCase));
                result.Add(new RoutingOption { Id = row.Account.Id, Name = row.Account.DisplayName,
                    Available = demo || (profile != null && profile.Available), Note = profile == null ? "尚未登入 Bridge" : profile.Note });
            }
            result.AddRange(supplied.Where(p => !pending.Any(id => String.Equals(id, p.Id, StringComparison.OrdinalIgnoreCase)) &&
                !rows.Any(r => String.Equals(r.Account.Id, p.Id, StringComparison.OrdinalIgnoreCase))));
            foreach (string id in new[] { data.Settings.PrimaryProfile, data.Settings.SecondaryProfile })
                if (!String.IsNullOrEmpty(id) && !result.Any(p => String.Equals(p.Id, id, StringComparison.OrdinalIgnoreCase)))
                    result.Add(new RoutingOption { Id = id, Name = "原設定的帳號", Available = false, Note = "帳號無法使用" });
            return result.ToArray();
        }
        private static RoutingOption[] RoutingProfileChoices(RoutingOption[] profiles, string effective, string fallback)
        {
            var active = profiles.FirstOrDefault(p => String.Equals(p.Id, effective, StringComparison.OrdinalIgnoreCase));
            var options = new List<RoutingOption> { new RoutingOption { Id = "", Name = "自動（" + (active == null ? fallback : active.Name) + "）", Available = true } };
            options.AddRange(profiles.Select(p => new RoutingOption { Id = p.Id, Name = p.Name + (p.Available ? "" : "（無法使用：" + (p.Note ?? "尚未登入") + "）"), Available = true }));
            return options.ToArray();
        }
        private void BindRoutingProfiles(RoutingResponse data)
        {
            string first = routingPrimary.SelectedValue as string ?? data.Settings.PrimaryProfile ?? "";
            string second = routingSecondary.SelectedValue as string ?? data.Settings.SecondaryProfile ?? "";
            var profiles = BuildRoutingProfiles(data);
            routingProfileChanging = true;
            routingPrimary.ItemsSource = RoutingProfileChoices(profiles, data.EffectivePrimary, "目前桌面帳號");
            routingSecondary.ItemsSource = RoutingProfileChoices(profiles, data.EffectiveSecondary, "codex-secondary");
            routingPrimary.SelectedValue = first; routingSecondary.SelectedValue = second;
            previousPrimary = first; previousSecondary = second;
            routingProfileChanging = false;
        }
        private void RoutingProfileChanged(bool primary)
        {
            // WPF can raise SelectionChanged before SelectedValue has been updated.
            var first = routingPrimary.SelectedItem as RoutingOption;
            var second = routingSecondary.SelectedItem as RoutingOption;
            if (routingProfileChanging || first == null || second == null) return;
            MarkRoutingChanged();
            string chosen = primary ? first.Id : second.Id;
            string other = primary ? second.Id : first.Id;
            if (String.IsNullOrEmpty(other)) other = primary ? routingData.EffectiveSecondary : routingData.EffectivePrimary;
            if (!String.IsNullOrEmpty(chosen) && String.Equals(chosen, other, StringComparison.OrdinalIgnoreCase))
            {
                string previous = primary ? previousPrimary : previousSecondary;
                if (String.IsNullOrEmpty(previous)) previous = primary ? routingData.EffectivePrimary : routingData.EffectiveSecondary;
                routingProfileChanging = true;
                if (primary) routingSecondary.SelectedValue = previous ?? "";
                else routingPrimary.SelectedValue = previous ?? "";
                routingProfileChanging = false;
            }
            previousPrimary = ((RoutingOption)routingPrimary.SelectedItem).Id;
            previousSecondary = ((RoutingOption)routingSecondary.SelectedItem).Id;
        }
        private async Task LoadRouting(bool preserveEdits = false)
        {
            var content = Element<StackPanel>("RoutingContent");
            refreshRouting.IsEnabled = routingSave.IsEnabled = content.IsEnabled = false;
            routingBusy = true;
            routingStatus.Text = "正在讀取設定…";
            try
            {
                string raw = demo ? Json.Encode(DemoRouting()) : await BridgeQuotaReader.RoutingAsync("routing", null, CancellationToken.None);
                var data = String.IsNullOrEmpty(raw) ? null : Json.Decode<RoutingResponse>(raw);
                if (data == null || data.Settings == null || data.ImageOptions == null || data.Sources == null || data.Settings.Rules == null || data.Settings.Rules.Length > 32)
                { routingStatus.Text = data != null && !String.IsNullOrEmpty(data.Error) ? data.Error : "無法讀取模型與規則，請確認 AI Bridge 已安裝。"; return; }
                if (preserveEdits && routingData != null)
                {
                    data.Settings.Rules = routingRules.ToArray();
                    data.Settings.Image = routingImage.SelectedValue as string;
                    data.Settings.PrimaryProfile = routingPrimary.SelectedValue as string;
                    data.Settings.SecondaryProfile = routingSecondary.SelectedValue as string;
                }
                BindRouting(data);
                routingStatus.Text = !String.IsNullOrEmpty(data.Error) ? data.Error : demo ? "示範模式，變更不會寫入設定。" :
                    routingDirty ? "有尚未儲存的變更" : "已載入設定";
            }
            catch { routingStatus.Text = "無法讀取模型與規則，請稍後再試。"; }
            finally
            {
                content.IsEnabled = refreshRouting.IsEnabled = true;
                routingSave.IsEnabled = routingData != null;
                routingBusy = false;
            }
        }
        private static ComboBox RoutingChoice(IEnumerable<RoutingOption> options, string value, Action<string> changed)
        {
            var box = new ComboBox { ItemsSource = options, SelectedValuePath = "Id", SelectedValue = value };
            box.SelectionChanged += delegate { var item = box.SelectedItem as RoutingOption; if (item != null) changed(item.Id); };
            return box;
        }
        private static RoutingOption[] Choices(params string[] pairs)
        {
            var result = new List<RoutingOption>(); for (int i = 0; i < pairs.Length; i += 2) result.Add(new RoutingOption { Id = pairs[i], Name = pairs[i + 1], Available = true }); return result.ToArray();
        }
        private static readonly RoutingOption[] TaskChoices = Choices("any", "所有任務", "opus_preferred", "較適合 Opus 的任務", "large_frontend", "大型網頁前端");
        private static readonly RoutingOption[] WindowChoices = Choices("minimum", "最低剩餘", "five_hour", "5 小時剩餘", "weekly", "每週剩餘");

        private static string OptionName(IEnumerable<RoutingOption> options, string id)
        {
            var item = options.FirstOrDefault(o => o.Id == id);
            return item == null ? id : item.ToString();
        }

        private void RenderRoutingRules(RoutingRule reveal = null)
        {
            routingRows.Children.Clear();
            percentBoxes.Clear();
            routingAdd.IsEnabled = routingRules.Count < 32 && routingData.Sources.Any(o => !o.TargetOnly);
            if (routingRules.Count == 0) routingRows.Children.Add(Caption("尚無規則，文字任務由主 Codex 處理。"));
            for (int i = 0; i < routingRules.Count; i++)
            {
                var rule = routingRules[i];
                var card = RuleCard(rule, i);
                routingRows.Children.Add(card);
                if (rule == reveal)
                {
                    RoutedEventHandler loaded = null;
                    loaded = delegate { card.Loaded -= loaded; card.BringIntoView(); };
                    card.Loaded += loaded;
                }
            }
        }

        private Border RuleCard(RoutingRule rule, int index)
        {
            var body = new StackPanel();
            var card = RoutingCard(body);
            var task = Caption("", 15, true);
            var quota = Caption("");
            var target = Caption("", 14, true);
            target.Foreground = RosterTheme.Primary;
            target.Margin = new Thickness(0, 5, 0, 0);
            quota.Margin = new Thickness(0, 8, 0, 0);
            var enabled = new CheckBox { IsChecked = rule.Enabled, VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 12, 0), FontSize = 13, Cursor = System.Windows.Input.Cursors.Hand };
            var number = new Border { Child = Caption((index + 1).ToString("00"), 13, true), Background = RosterTheme.Mist,
                Padding = new Thickness(8, 5, 8, 5), CornerRadius = new CornerRadius(7), Margin = new Thickness(0, 0, 12, 0),
                VerticalAlignment = VerticalAlignment.Center };
            var heading = new DockPanel();
            heading.Children.Add(number);
            heading.Children.Add(enabled);
            heading.Children.Add(task);
            var actions = new WrapPanel { HorizontalAlignment = HorizontalAlignment.Right };
            var editor = new StackPanel { Margin = new Thickness(0, 14, 0, 0) };
            var edit = new Button();
            Action update = delegate {
                bool open = expandedRules.Contains(rule);
                editor.Visibility = open ? Visibility.Visible : Visibility.Collapsed;
                edit.Content = open ? "收合" : "編輯";
                card.BorderBrush = open ? RosterTheme.Lavender : RosterTheme.SoftGold;
                enabled.Content = rule.Enabled ? "啟用" : "停用";
                enabled.Foreground = rule.Enabled ? RosterTheme.Primary : RosterTheme.Muted;
                task.Text = OptionName(TaskChoices, rule.TaskFit ?? "any");
                quota.Text = "當　" + OptionName(routingData.Sources, rule.Source) + "  ·  " +
                    OptionName(WindowChoices, rule.Window) + " " + rule.Operator + " " +
                    (invalidPercent.ContainsKey(rule) ? "請輸入 0 至 100" : rule.Percent.ToString(CultureInfo.InvariantCulture) + "%");
                target.Text = "→　" + OptionName(routingData.Sources, rule.Target);
                target.Foreground = rule.Enabled ? RosterTheme.Primary : RosterTheme.Muted;
            };
            Action changed = delegate { MarkRoutingChanged(); update(); };
            enabled.Checked += delegate { rule.Enabled = true; changed(); };
            enabled.Unchecked += delegate { rule.Enabled = false; changed(); };
            foreach (string op in new[] { "上移", "下移", "編輯", "刪除" })
            {
                var button = op == "編輯" ? edit : new Button { Content = op };
                button.Padding = new Thickness(10, 5, 10, 5);
                button.Margin = new Thickness(5, 0, 0, 0);
                button.IsEnabled = op == "上移" ? index > 0 : op != "下移" || index < routingRules.Count - 1;
                if (op == "刪除") button.Foreground = RosterTheme.Warning;
                if (op == "編輯") { button.Background = RosterTheme.Mist; button.BorderBrush = Brushes.Transparent; }
                button.Click += delegate {
                    if (op == "編輯")
                    {
                        if (!expandedRules.Add(rule)) expandedRules.Remove(rule);
                        update();
                        return;
                    }
                    MarkRoutingChanged();
                    routingRules.RemoveAt(index);
                    if (op == "刪除")
                    {
                        expandedRules.Remove(rule);
                        invalidPercent.Remove(rule);
                        RenderRoutingRules();
                    }
                    else
                    {
                        routingRules.Insert(index + (op == "上移" ? -1 : 1), rule);
                        RenderRoutingRules(rule);
                    }
                };
                actions.Children.Add(button);
            }
            body.Children.Add(Pair(heading, actions, 565));
            body.Children.Add(quota);
            body.Children.Add(target);
            body.Children.Add(editor);
            var fit = RoutingChoice(TaskChoices, rule.TaskFit ?? "any", v => { rule.TaskFit = v; changed(); });
            var source = RoutingChoice(routingData.Sources.Where(o => !o.TargetOnly), rule.Source, v => { rule.Source = v; changed(); });
            editor.Children.Add(Pair(Field("任務類型", fit), Field("檢查額度的模型", source)));
            var window = RoutingChoice(WindowChoices, rule.Window, v => { rule.Window = v; changed(); });
            var compare = RoutingChoice(Choices(">", ">", ">=", ">=", "<", "<", "<=", "<=", "=", "="), rule.Operator, v => { rule.Operator = v; changed(); });
            compare.Width = 80;
            var percent = new TextBox { Text = invalidPercent.ContainsKey(rule) ? invalidPercent[rule] : rule.Percent.ToString(CultureInfo.InvariantCulture),
                Width = 76, Margin = new Thickness(8, 0, 6, 0), VerticalContentAlignment = VerticalAlignment.Center };
            percentBoxes.Add(rule, percent);
            System.Windows.Automation.AutomationProperties.SetName(compare, "比較運算子");
            System.Windows.Automation.AutomationProperties.SetName(percent, "剩餘百分比");
            percent.TextChanged += delegate {
                double parsed;
                if (Double.TryParse(percent.Text, NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) && parsed >= 0 && parsed <= 100)
                {
                    rule.Percent = parsed;
                    invalidPercent.Remove(rule);
                }
                else invalidPercent[rule] = percent.Text;
                changed();
            };
            var threshold = new StackPanel { Orientation = Orientation.Horizontal };
            threshold.Children.Add(compare);
            threshold.Children.Add(percent);
            threshold.Children.Add(Caption("%", 14));
            var limits = Pair(Field("額度期間", window), Field("剩餘門檻", threshold), 425);
            limits.Margin = new Thickness(0, 12, 0, 12);
            editor.Children.Add(limits);
            editor.Children.Add(Field("符合時分派給", RoutingChoice(routingData.Sources, rule.Target, v => { rule.Target = v; changed(); })));
            update();
            return card;
        }

        private async Task SaveRouting()
        {
            if (routingBusy || routingData == null) return;
            var invalid = routingRules.FirstOrDefault(invalidPercent.ContainsKey);
            if (invalid != null)
            {
                routingStatus.Text = "請輸入 0 至 100 之間的剩餘百分比。";
                if (expandedRules.Add(invalid)) RenderRoutingRules(invalid);
                percentBoxes[invalid].BringIntoView();
                percentBoxes[invalid].Focus();
                return;
            }
            if (routingImage.SelectedValue == null || routingRules.Any(r => String.IsNullOrEmpty(r.Source) || String.IsNullOrEmpty(r.Target))) { routingStatus.Text = "請選擇圖片模型與每條規則的來源和目標。"; return; }
            string primary = routingPrimary.SelectedValue as string, secondary = routingSecondary.SelectedValue as string;
            if (primary == null || secondary == null) { routingStatus.Text = "請選擇主、副 Codex 帳號。"; return; }
            var profiles = BuildRoutingProfiles(routingData);
            if (new[] { primary, secondary }.Any(id => !String.IsNullOrEmpty(id) && !profiles.Any(p => p.Id == id && p.Available)))
            { routingStatus.Text = "選擇的帳號無法使用，請先登入或選擇其他帳號。"; return; }
            string effectivePrimary = String.IsNullOrEmpty(primary) ? routingData.EffectivePrimary : primary;
            string effectiveSecondary = String.IsNullOrEmpty(secondary) ? routingData.EffectiveSecondary : secondary;
            if (!String.IsNullOrEmpty(effectivePrimary) && String.Equals(effectivePrimary, effectiveSecondary, StringComparison.OrdinalIgnoreCase))
            { routingStatus.Text = "主、副 Codex 不能使用相同帳號。"; return; }
            var settings = new RoutingSettings { Image = (string)routingImage.SelectedValue, PrimaryProfile = primary, SecondaryProfile = secondary, Rules = routingRules.ToArray() };
            if (demo) { routingStatus.Text = "示範模式：設定未寫入。"; return; }
            var content = Element<StackPanel>("RoutingContent");
            refreshRouting.IsEnabled = routingSave.IsEnabled = content.IsEnabled = false;
            routingBusy = true;
            routingStatus.Text = "正在儲存設定…";
            try
            {
                string raw = await BridgeQuotaReader.RoutingAsync("save-routing", Json.Encode(settings), CancellationToken.None);
                var data = String.IsNullOrEmpty(raw) ? null : Json.Decode<RoutingResponse>(raw);
                if (data == null || !String.IsNullOrEmpty(data.Error)) { routingStatus.Text = data != null && !String.IsNullOrEmpty(data.Error) ? data.Error : "儲存失敗，請稍後再試。"; return; }
                BindRouting(data);
                routingDirty = false;
                routingStatus.Text = "設定已儲存。";
            }
            catch { routingStatus.Text = "儲存失敗，請稍後再試。"; }
            finally
            {
                refreshRouting.IsEnabled = routingSave.IsEnabled = content.IsEnabled = true;
                routingBusy = false;
            }
        }
    }
}
