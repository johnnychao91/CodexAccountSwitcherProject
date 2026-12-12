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
        public override string ToString() { return (Name ?? Id) + (Available ? "" : "（不可用）"); }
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
        private TextBlock routingStatus, routingDecision, routingNotes;
        private Button routingSave, routingAdd, addClaude, loginClaude;
        private bool routingBusy;

        private void InitializeRoutingPage()
        {
            Click("RoutingNav", delegate { ShowRoutingPage(); });
            Click("ProfileRolesButton", delegate { ShowRoutingPage(); });
            var root = Element<Grid>("RoutingPage");
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            var title = new TextBlock { Text = "模型與規則", FontSize = 26, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 16) };
            root.Children.Add(title);
            var scroll = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled };
            Grid.SetRow(scroll, 1); root.Children.Add(scroll);
            var panel = new StackPanel(); scroll.Content = panel;
            panel.Children.Add(new TextBlock { Text = "Codex 帳號設定", FontSize = 18, FontWeight = FontWeights.SemiBold });
            panel.Children.Add(new TextBlock { Text = "從現有設定檔選擇主、副 Codex。只影響新分派的工作，不會切換桌面登入。", Foreground = RosterTheme.Muted, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 6, 0, 8) });
            panel.Children.Add(new TextBlock { Text = "主 Codex" });
            routingPrimary = new ComboBox { MinHeight = 34, Margin = new Thickness(0, 4, 0, 10), SelectedValuePath = "Id" }; panel.Children.Add(routingPrimary);
            panel.Children.Add(new TextBlock { Text = "副 Codex" });
            routingSecondary = new ComboBox { MinHeight = 34, Margin = new Thickness(0, 4, 0, 22), SelectedValuePath = "Id" }; panel.Children.Add(routingSecondary);
            routingPrimary.SelectionChanged += delegate { RoutingProfileChanged(true); };
            routingSecondary.SelectionChanged += delegate { RoutingProfileChanged(false); };
            panel.Children.Add(new TextBlock { Text = "圖片預設模型", FontSize = 18, FontWeight = FontWeights.SemiBold });
            panel.Children.Add(new TextBlock { Text = "未指定生圖模型時優先使用此選項。單次指定的模型優先。", Foreground = RosterTheme.Muted, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 6, 0, 8) });
            routingImage = new ComboBox { MinHeight = 34, Margin = new Thickness(0, 0, 0, 22) }; panel.Children.Add(routingImage);
            panel.Children.Add(new TextBlock { Text = "文字任務分派規則", FontSize = 18, FontWeight = FontWeights.SemiBold });
            panel.Children.Add(new TextBlock { Text = "主 Codex 判斷任務類型，再依序套用符合條件的額度規則。無符合項目時由主 Codex 處理，不會切換登入帳號。", Foreground = RosterTheme.Muted, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 6, 0, 12) });
            panel.Children.Add(new TextBlock { Text = "原生 Claude Code", FontSize = 16, FontWeight = FontWeights.SemiBold });
            panel.Children.Add(new TextBlock { Text = "優先使用獨立 CLI，找不到時會檢查桌面版內建的官方 Claude Code。桌面版與 CLI 登入狀態可能不同。請按下方按鈕完成 CLI 登入，再重新開啟此頁確認。原生 Claude 僅接收文字及指定檔案，與 Antigravity 分開計算。", TextWrapping = TextWrapping.Wrap, Foreground = RosterTheme.Muted, Margin = new Thickness(0, 5, 0, 10) });
            addClaude = new Button { Content = "加入 Claude Code 到 Bridge", HorizontalAlignment = HorizontalAlignment.Left,
                Margin = new Thickness(0, 0, 0, 10), Visibility = Visibility.Collapsed };
            addClaude.Click += async delegate {
                if (demo || routingBusy) return;
                addClaude.IsEnabled = false;
                try {
                    var result = await BridgeQuotaReader.RoutingAsync("add-agent claude claude", null, CancellationToken.None);
                    if (String.IsNullOrEmpty(result)) { addClaude.Content = "加入失敗，請檢查 agents.toml 的 claude ID"; return; }
                    addClaude.Visibility = Visibility.Collapsed;
                    await LoadRouting(true);
                } finally { addClaude.IsEnabled = true; }
            };
            panel.Children.Add(addClaude);
            loginClaude = new Button { Content = "開啟 Claude Code 官方登入", HorizontalAlignment = HorizontalAlignment.Left,
                Margin = new Thickness(0, 0, 0, 10), Visibility = Visibility.Collapsed };
            loginClaude.Click += async delegate {
                if (demo || routingBusy) return;
                loginClaude.IsEnabled = false;
                loginClaude.Content = "請在終端機完成登入…";
                try {
                    var result = await BridgeQuotaReader.RoutingAsync("auth claude --provider claude", null, CancellationToken.None);
                    if (String.IsNullOrEmpty(result)) { loginClaude.Content = "登入未完成，按此重試"; return; }
                    loginClaude.Content = "開啟 Claude Code 官方登入";
                    await LoadRouting(true);
                } finally { loginClaude.IsEnabled = true; }
            };
            panel.Children.Add(loginClaude);
            routingNotes = new TextBlock { TextWrapping = TextWrapping.Wrap, Foreground = RosterTheme.Muted, Margin = new Thickness(0, 0, 0, 12) };
            panel.Children.Add(routingNotes);
            routingRows = new StackPanel(); panel.Children.Add(routingRows);
            routingAdd = new Button { Content = "＋ 新增規則", HorizontalAlignment = HorizontalAlignment.Left, Padding = new Thickness(12, 7, 12, 7), Margin = new Thickness(0, 4, 0, 18) };
            routingAdd.Click += delegate { if (routingRules.Count < 32) { var source = routingData.Sources.FirstOrDefault(o => o.Id == "antigravity:gpt") ?? routingData.Sources.First();
                routingRules.Add(new RoutingRule { Enabled = true, Source = source.Id, Window = "minimum", Operator = ">", Percent = 0, Target = source.Id }); RenderRoutingRules(); } };
            panel.Children.Add(routingAdd);
            routingDecision = new TextBlock { TextWrapping = TextWrapping.Wrap, Foreground = RosterTheme.Primary, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 12) }; panel.Children.Add(routingDecision);
            routingStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, Foreground = RosterTheme.Muted, Margin = new Thickness(0, 0, 0, 10) }; panel.Children.Add(routingStatus);
            routingSave = new Button { Content = "儲存設定", Background = RosterTheme.Primary, Foreground = Brushes.White, BorderThickness = new Thickness(0), HorizontalAlignment = HorizontalAlignment.Left };
            routingSave.Click += async delegate { await SaveRouting(); }; panel.Children.Add(routingSave);
            routingSave.IsEnabled = false; routingAdd.IsEnabled = false;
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
            return new RoutingResponse { ImageOptions = new[] { new RoutingOption { Id = "primary:image", Name = "Codex 內建生圖", Available = true }, new RoutingOption { Id = "antigravity:image", Name = "Antigravity Nano Banana 2", Available = true } },
                Sources = new[] { new RoutingOption { Id = "antigravity:gpt", Name = "Antigravity GPT", Available = false, Note = "共用額度剩餘 100%，目前模型清單沒有可指定的 GPT。" }, new RoutingOption { Id = "primary:gpt", Name = "主 Codex", Available = true } },
                Settings = new RoutingSettings { Image = "primary:image", Rules = new[] { new RoutingRule { Enabled = true, Source = "antigravity:gpt", Window = "minimum", Operator = ">", Percent = 0, Target = "antigravity:gpt" } } }, Decision = "第 1 條目標不可用，由主 Codex 處理（示範資料）" };
        }
        private void BindRouting(RoutingResponse data)
        {
            routingData = data;
            addClaude.Visibility = demo || data.Sources.Any(o => o.TargetOnly) ? Visibility.Collapsed : Visibility.Visible;
            loginClaude.Visibility = !demo && data.Sources.Any(o => o.TargetOnly && o.Id == "claude:sonnet" && o.CanLogin)
                ? Visibility.Visible : Visibility.Collapsed;
            routingProfileChanging = true; routingPrimary.SelectedIndex = -1; routingSecondary.SelectedIndex = -1; routingProfileChanging = false;
            BindRoutingProfiles(data);
            routingRules.Clear();
            routingRules.AddRange(data.Settings.Rules);
            routingImage.ItemsSource = data.ImageOptions;
            routingImage.SelectedValuePath = "Id";
            routingImage.SelectedValue = data.Settings.Image;
            routingNotes.Text = String.Join(Environment.NewLine, data.Sources.Concat(data.ImageOptions.Where(o => !o.Available))
                .Where(o => !String.IsNullOrEmpty(o.Note)).Select(o => o.Name + "  ·  " + o.Note));
            routingDecision.Text = "已儲存規則的判定　" + (data.Decision ?? "尚無結果");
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
            routingBusy = true; routingStatus.Text = "正在讀取設定…";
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
                routingStatus.Text = !String.IsNullOrEmpty(data.Error) ? data.Error : demo ? "示範模式，變更不會寫入設定。" : "修改後請儲存設定。";
                routingSave.IsEnabled = true;
            }
            catch { routingStatus.Text = "無法讀取模型與規則，請稍後再試。"; }
            finally { routingBusy = false; }
        }
        private static ComboBox RoutingChoice(IEnumerable<RoutingOption> options, string value, Action<string> changed)
        {
            var box = new ComboBox { MinWidth = 64, MaxWidth = 240, MinHeight = 30, Margin = new Thickness(3), ItemsSource = options, SelectedValuePath = "Id", SelectedValue = value };
            box.SelectionChanged += delegate { if (box.SelectedValue != null) changed((string)box.SelectedValue); };
            return box;
        }
        private static RoutingOption[] Choices(params string[] pairs)
        {
            var result = new List<RoutingOption>(); for (int i = 0; i < pairs.Length; i += 2) result.Add(new RoutingOption { Id = pairs[i], Name = pairs[i + 1], Available = true }); return result.ToArray();
        }
        private void RenderRoutingRules()
        {
            routingRows.Children.Clear(); routingAdd.IsEnabled = routingRules.Count < 32;
            for (int i = 0; i < routingRules.Count; i++)
            {
                int index = i; var rule = routingRules[i];
                var card = new Border { Background = RosterTheme.Surface, BorderBrush = RosterTheme.SoftGold, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(10), Padding = new Thickness(14), Margin = new Thickness(0, 0, 0, 10) };
                var body = new StackPanel(); card.Child = body; routingRows.Children.Add(card);
                var top = new DockPanel { LastChildFill = false }; body.Children.Add(top);
                var enabled = new CheckBox { Content = "規則 " + (i + 1), IsChecked = rule.Enabled, FontWeight = FontWeights.SemiBold, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0) };
                enabled.Checked += delegate { rule.Enabled = true; }; enabled.Unchecked += delegate { rule.Enabled = false; }; top.Children.Add(enabled);
                foreach (var action in new[] { "上移", "下移", "移除" })
                {
                    string op = action; var b = new Button { Content = op, Padding = new Thickness(8, 4, 8, 4), Margin = new Thickness(3, 0, 0, 0), IsEnabled = op == "上移" ? i > 0 : op == "下移" ? i < routingRules.Count - 1 : true };
                    b.Click += delegate { if (op == "移除") routingRules.RemoveAt(index); else { int next = index + (op == "上移" ? -1 : 1); routingRules.RemoveAt(index); routingRules.Insert(next, rule); } RenderRoutingRules(); }; top.Children.Add(b);
                }
                var condition = new WrapPanel { Margin = new Thickness(0, 10, 0, 0) }; body.Children.Add(condition);
                condition.Children.Add(new TextBlock { Text = "如果", VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 4, 0) });
                condition.Children.Add(RoutingChoice(Choices("any", "所有任務", "opus_preferred", "較適合 Opus 的任務", "large_frontend", "大型網頁前端"),
                    rule.TaskFit ?? "any", v => rule.TaskFit = v));
                condition.Children.Add(RoutingChoice(routingData.Sources.Where(o => !o.TargetOnly), rule.Source, v => rule.Source = v));
                condition.Children.Add(RoutingChoice(Choices("minimum", "最低剩餘", "five_hour", "5 小時", "weekly", "每週"), rule.Window, v => rule.Window = v));
                condition.Children.Add(RoutingChoice(Choices(">", ">", ">=", ">=", "<", "<", "<=", "<=", "=", "="), rule.Operator, v => rule.Operator = v));
                var percent = new TextBox { Text = rule.Percent.ToString(CultureInfo.InvariantCulture), Width = 60, MinHeight = 30, Margin = new Thickness(3), VerticalContentAlignment = VerticalAlignment.Center, Tag = rule };
                percent.TextChanged += delegate { double parsed; if (Double.TryParse(percent.Text, NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) && !Double.IsNaN(parsed) && !Double.IsInfinity(parsed) && parsed >= 0 && parsed <= 100) rule.Percent = parsed; };
                condition.Children.Add(percent); condition.Children.Add(new TextBlock { Text = "%", VerticalAlignment = VerticalAlignment.Center });
                var then = new WrapPanel { Margin = new Thickness(0, 5, 0, 0) }; body.Children.Add(then);
                then.Children.Add(new TextBlock { Text = "則使用", VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 4, 0) });
                then.Children.Add(RoutingChoice(routingData.Sources, rule.Target, v => rule.Target = v));
            }
        }
        private async Task SaveRouting()
        {
            if (routingBusy || routingData == null) return;
            foreach (Border card in routingRows.Children)
            {
                var body = (StackPanel)card.Child; var condition = (WrapPanel)body.Children[1];
                var box = condition.Children.OfType<TextBox>().Single(); double value;
                if (!Double.TryParse(box.Text, NumberStyles.Float, CultureInfo.InvariantCulture, out value) || Double.IsNaN(value) || Double.IsInfinity(value) || value < 0 || value > 100)
                { routingStatus.Text = "請輸入 0 到 100 之間的剩餘百分比。"; box.Focus(); return; }
                ((RoutingRule)box.Tag).Percent = value;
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
            routingBusy = true; routingSave.IsEnabled = routingAdd.IsEnabled = routingRows.IsEnabled = routingImage.IsEnabled = routingPrimary.IsEnabled = routingSecondary.IsEnabled = false;
            try
            {
                string raw = await BridgeQuotaReader.RoutingAsync("save-routing", Json.Encode(settings), CancellationToken.None);
                var data = String.IsNullOrEmpty(raw) ? null : Json.Decode<RoutingResponse>(raw);
                if (data == null || !String.IsNullOrEmpty(data.Error)) { routingStatus.Text = data != null && !String.IsNullOrEmpty(data.Error) ? data.Error : "儲存失敗，請稍後再試。"; return; }
                BindRouting(data); routingStatus.Text = "設定已儲存。";
            }
            catch { routingStatus.Text = "儲存失敗，請稍後再試。"; }
            finally { routingBusy = false; routingSave.IsEnabled = routingRows.IsEnabled = routingImage.IsEnabled = routingPrimary.IsEnabled = routingSecondary.IsEnabled = true; routingAdd.IsEnabled = routingRules.Count < 32; }
        }
    }
}
