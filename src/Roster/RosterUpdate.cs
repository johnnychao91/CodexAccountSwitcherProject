using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;

namespace CodexAccountSwitcher
{
    internal sealed class RosterUpdate
    {
        private const string Site = "https://codexroster.tolanir.com/";
        private const int MaxDownload = 128 * 1024 * 1024;
        private const long MaxExpanded = 512L * 1024 * 1024;
        internal static readonly string Root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CodexRoster");
        internal static readonly Version Current = ParseVersion(Resource("RosterVersion.txt"));
        internal static readonly string PublicKey = Resource("release-public-key.xml");
        internal readonly Version Target;
        private readonly string hash;
        private readonly int size;

        private RosterUpdate(Version version, string sha, int bytes)
        {
            Target = version; hash = sha; size = bytes;
        }

        private static string Resource(string name)
        {
            using (var stream = typeof(RosterUpdate).Assembly.GetManifestResourceStream(name))
            {
                if (stream == null) return null;
                using (var reader = new StreamReader(stream)) return reader.ReadToEnd();
            }
        }

        internal static Version ParseVersion(string value)
        {
            Version version;
            if (value == null || !Regex.IsMatch(value, @"\A[0-9]{1,10}\.[0-9]{1,10}\.[0-9]{1,10}\z") ||
                !Version.TryParse(value, out version) || version.ToString() != value)
                throw new InvalidDataException("Invalid version");
            return version;
        }

        internal static RosterUpdate Verify(string json, string key, Version current)
        {
            var fields = new JavaScriptSerializer { RecursionLimit = 4, MaxJsonLength = 16384 }
                .Deserialize<Dictionary<string, object>>(json);
            Version version = ParseVersion(fields["version"] as string);
            string sha = (fields["sha256"] as string ?? "").ToLowerInvariant();
            int bytes = fields["size"] is int ? (int)fields["size"] : 0;
            if (!Regex.IsMatch(sha, @"\A[0-9a-f]{64}\z") || bytes < 1 || bytes > MaxDownload || version < current)
                throw new InvalidDataException("Invalid release");
            byte[] signed = Encoding.UTF8.GetBytes(version + "\n" + sha + "\n" + bytes.ToString(CultureInfo.InvariantCulture));
            using (var rsa = RSA.Create())
            {
                rsa.FromXmlString(key);
                if (rsa.KeySize < 2048 || !rsa.VerifyData(signed, Convert.FromBase64String((string)fields["signature"]),
                    HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1)) throw new CryptographicException();
            }
            return version == current ? null : new RosterUpdate(version, sha, bytes);
        }

        private static long CopyBounded(Stream input, Stream output, long limit)
        {
            byte[] buffer = new byte[32768];
            long total = 0;
            int read;
            while ((read = input.Read(buffer, 0, buffer.Length)) != 0)
            {
                total += read;
                if (total > limit) throw new InvalidDataException("Size limit exceeded");
                output.Write(buffer, 0, read);
            }
            return total;
        }

        private static void Get(string file, Stream output, int limit, int timeout)
        {
            var request = WebRequest.CreateHttp(Site + file);
            request.Method = "GET";
            request.AllowAutoRedirect = false;
            request.Timeout = timeout;
            request.ReadWriteTimeout = 15000;
            request.CachePolicy = new System.Net.Cache.RequestCachePolicy(System.Net.Cache.RequestCacheLevel.NoCacheNoStore);
            using (var timer = new Timer(delegate { request.Abort(); }, null, timeout, Timeout.Infinite))
            using (var response = (HttpWebResponse)request.GetResponse())
            {
                if (response.StatusCode != HttpStatusCode.OK || response.ContentLength > limit ||
                    response.ResponseUri != request.RequestUri) throw new InvalidDataException("Invalid response");
                using (var stream = response.GetResponseStream()) CopyBounded(stream, output, limit);
            }
        }

        internal static RosterUpdate Check()
        {
            if (PublicKey == null) throw new CryptographicException();
            using (var buffer = new MemoryStream())
            {
                Get("latest.json", buffer, 16384, 20000);
                return Verify(new UTF8Encoding(false, true).GetString(buffer.ToArray()), PublicKey, Current);
            }
        }

        internal void Download()
        {
            if (!Path.IsPathRooted(Root)) throw new IOException("Local application data unavailable");
            EnsureDirectory(Root);
            string path = Path.Combine(Root, Guid.NewGuid().ToString("N") + ".tmp");
            using (var zip = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None, 32768, FileOptions.DeleteOnClose))
            {
                Get("CodexRoster-" + Target + ".zip", zip, size, 180000);
                Install(zip, Root);
            }
        }

        private static void EnsureDirectory(string path)
        {
            Directory.CreateDirectory(path);
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException("Unexpected link");
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool MoveFileEx(string source, string destination, int flags);

        internal void Install(Stream zip, string root)
        {
            if (zip.Length != size) throw new InvalidDataException("Wrong package size");
            zip.Position = 0;
            using (var sha = SHA256.Create())
                if (BitConverter.ToString(sha.ComputeHash(zip)).Replace("-", "").ToLowerInvariant() != hash)
                    throw new CryptographicException();
            zip.Position = 0;
            EnsureDirectory(root);
            string versions = Path.Combine(root, "versions");
            EnsureDirectory(versions);
            string id = Guid.NewGuid().ToString("N");
            string stage = Path.Combine(versions, "." + id);
            string destination = Path.Combine(versions, Target.ToString());
            string marker = Path.Combine(root, "current.txt");
            string pending = Path.Combine(root, id + ".tmp");
            // Serialize publication across Windows sessions. Never replace an existing version directory.
            using (var gate = new FileStream(Path.Combine(root, "update.lock"), FileMode.OpenOrCreate, FileAccess.Write, FileShare.None))
            {
                if (File.Exists(marker) && ReadVersion(marker) >= Target) throw new InvalidDataException("Already installed");
                EnsureDirectory(stage);
                try
                {
                    Extract(zip, stage);
                    File.WriteAllText(pending, Target.ToString());
                    Directory.Move(stage, destination);
                    try
                    {
                        const int ReplaceExisting = 1, WriteThrough = 8;
                        if (!MoveFileEx(pending, marker, ReplaceExisting | WriteThrough))
                            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                    }
                    catch { Directory.Move(destination, stage); throw; }
                }
                finally
                {
                    if (Directory.Exists(stage)) Directory.Delete(stage, true);
                    File.Delete(pending);
                }
            }
        }

        private static Version ReadVersion(string file)
        {
            var info = new FileInfo(file);
            if (info.Length > 40 || (info.Attributes & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException();
            return ParseVersion(File.ReadAllText(file));
        }

        internal static string FindNewer(string root, Version current)
        {
            string marker = Path.Combine(root, "current.txt");
            if (!File.Exists(marker)) return null;
            Version target = ReadVersion(marker);
            if (target <= current) return null;
            string versions = Path.Combine(root, "versions");
            string dir = Path.Combine(versions, target.ToString());
            string exe = Path.Combine(dir, "CodexRoster.exe");
            foreach (string path in new[] { root, versions, dir, exe })
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException();
            return exe;
        }

        internal static bool LaunchNewer(bool restart)
        {
            if (PublicKey == null || !Path.IsPathRooted(Root)) return false;
            try
            {
                string exe = FindNewer(Root, Current);
                if (exe == null) return false;
                using (var child = Process.Start(new ProcessStartInfo(exe, restart ? "--updated" : "--current")
                    { UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(exe) }))
                    return child != null;
            }
            catch { return false; }
        }

        internal static readonly string[] Required = {
            "CodexRoster.exe", "CodexRoster.exe.config", "bridge_cli.py", "ai_bridge/__init__.py", "ai_bridge/cli.py",
            "Setup-Roster.cmd", "RosterVersion.txt", "pyproject.toml", "docs/roster-setup.md",
            "ai_bridge/setup.py", "ai_bridge/agents.example.toml", "ai_bridge/server.py",
            "ai_bridge/providers/__init__.py", "ai_bridge/providers/gemini-settings.json",
            "ManagedBridge.exe", "ManagedBridge.exe.config", "DesktopRuntimeHost.exe",
            "DesktopRuntimeHost.exe.config", "DesktopAppRelay.exe", "DesktopAppRelay.exe.config", "desktop-start.ps1",
            "codex-account-switcher-vscode.vsix"
        };

        private static void Extract(Stream zip, string stage)
        {
            var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var required = new HashSet<string>(Required, StringComparer.OrdinalIgnoreCase);
            long remaining = MaxExpanded;
            using (var archive = new ZipArchive(zip, ZipArchiveMode.Read, true, new UTF8Encoding(false, true)))
            {
                if (archive.Entries.Count > 4096) throw new InvalidDataException("Too many entries");
                foreach (var entry in archive.Entries)
                {
                    string name = entry.FullName.Replace('\\', '/');
                    bool directory = name.EndsWith("/", StringComparison.Ordinal);
                    if (directory) name = name.Substring(0, name.Length - 1);
                    int kind = (entry.ExternalAttributes >> 16) & 0xf000;
                    if (!names.Add(name) || name.Length > 220 || (entry.ExternalAttributes & 0x400) != 0 ||
                        (kind != 0 && kind != (directory ? 0x4000 : 0x8000)) ||
                        (!directory && (entry.ExternalAttributes & 0x10) != 0))
                        throw new InvalidDataException("Duplicate or special entry");
                    foreach (string part in name.Split('/'))
                    {
                        if (part.Length == 0 || part.TrimEnd(' ', '.') != part || part.Contains("~") ||
                            part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 ||
                            Regex.IsMatch(part.Split('.')[0].TrimEnd(), @"\A(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])\z",
                                RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
                            throw new InvalidDataException("Invalid Windows path");
                    }
                    string path = Path.GetFullPath(Path.Combine(stage, name));
                    if (!path.StartsWith(stage + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase) ||
                        entry.Length < 0 || entry.Length > remaining || (directory && entry.Length != 0))
                        throw new InvalidDataException("Invalid entry");
                    remaining -= entry.Length;
                    EnsureDirectory(directory ? path : Path.GetDirectoryName(path));
                    using (var input = entry.Open())
                    using (var output = directory ? Stream.Null : new FileStream(path, FileMode.CreateNew, FileAccess.Write))
                    {
                        if (CopyBounded(input, output, entry.Length) != entry.Length) throw new InvalidDataException("Truncated entry");
                    }
                    if (!directory && (entry.Length > 0 || name.Equals("ai_bridge/__init__.py", StringComparison.OrdinalIgnoreCase)))
                        required.Remove(name);
                }
            }
            if (required.Count != 0) throw new InvalidDataException("Incomplete installation");
        }
    }

    public sealed partial class MainView
    {
        internal bool RestartForUpdate { get; private set; }

        private async void CheckUpdate(object sender, RoutedEventArgs args)
        {
            var button = Element<Button>("CheckUpdateButton");
            var status = Element<TextBlock>("UpdateStatus");
            if (RosterUpdate.PublicKey == null) { status.Text = "此建置未內嵌發行公鑰，無法更新"; return; }
            button.IsEnabled = false;
            try
            {
                status.Text = "正在檢查更新…";
                var update = await Task.Run(() => RosterUpdate.Check());
                if (!Window.IsVisible || closing) return;
                if (update == null) { status.Text = "已是最新版"; return; }
                status.Text = "可下載 v" + update.Target;
                if (MessageBox.Show(Window, "目前版本 v" + RosterUpdate.Current + "，要下載並安裝 v" + update.Target +
                    " 嗎？\n完成後會重新啟動 Roster，並保留舊版及帳戶資料。", "檢查更新",
                    MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) != MessageBoxResult.Yes) return;
                if (OperationsBusy || desktopAutoStartChecking || automatic != null && automatic.IsRunning)
                {
                    status.Text = "請等目前操作完成後再檢查更新";
                    return;
                }
                await RunManual(async delegate
                {
                    status.Text = "正在下載、驗證及安裝…";
                    try
                    {
                        await Task.Run(() => update.Download());
                        RestartForUpdate = true;
                    }
                    catch (Exception error) { status.Text = UpdateError(error); }
                }, preserveMonitoring: true);
                if (RestartForUpdate) Window.Close();
            }
            catch (Exception error) { status.Text = UpdateError(error); }
            finally { button.IsEnabled = true; }
        }

        private static string UpdateError(Exception error)
        {
            if (error is WebException) return "更新連線失敗，請稍後再試";
            if (error is CryptographicException || error is InvalidDataException) return "更新驗證失敗，未切換版本";
            return "更新失敗，請檢查磁碟空間及權限或稍後重試";
        }
    }
}
