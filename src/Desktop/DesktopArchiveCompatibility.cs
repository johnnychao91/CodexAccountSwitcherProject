using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;

namespace CodexAccountSwitcher
{
    internal static class DesktopArchiveCompatibility
    {
        private const string ReviewedApp = "CF2EE1CE895DF9EE158EE61830D9D0F805C77D9B212AD0E159AE605AE04260C6";
        private const string ReviewedCli = "094D4DB493DE22025712CC5963854E7654B7C97F4CEE795E3E986270A0F4F6B4";
        private const string ReviewedContents = "11530809958CF5F76F2E85270AC7947611ACB78F366F9AA4154B699A58535429";
        private const string November20App = "F171B2B4B4011EC5CC243864B1E0FC674391EAC09C08CAD7DFBB58ABE8768003";
        private const string November20Cli = "49B0AD59A400C0812791D5F5518E9CDDB2A32E21E918801800655DBAB29382A1";
        private const string November20Contents = "20E7A7AA28C5C2572DF9ECA37D3B75683EFEDFD4A14637F8462F2F0C3618F43F";
        private const string November21App = "AF4D57201946260D2754172BC660EFF80B5398EA146EF466126886CCD0CF2514";
        private const string November21Cli = "180CC98D8BE7B3EDC1D881875692444D8462CDC00A8209C6093BC499F0918D30";
        private const string November21Contents = "638E83CBB51AC11F198639BB88214E74CCD901635D25B507FB25498E549391D4";
        private const string November21StoreUpdateApp = "21C2EAC7703B43611392234738F669A8AF23907585B231EBDE54CA3CB104CC82";
        private const string November21StoreUpdateCli = "4069ACDD8D101830F63EA5E2775883BFECF8A152AE87EE1B0EF9F14204F850F9";
        private const string November21StoreUpdateContents = "3FB5ED60A7E61CE656B6D2359151D2A981F4CE925518D4FD274AAED97258964E";
        private const string November24App = "EC582ED60D5A3F22F72A392D93F667F3964F0FBB196785B9B8BECB6E14B0CD99";
        private const string November24Cli = "6C5BB28FC2D290B649A060E4A88498511D0DF9E51321781573B685EA20835A7E";
        private const string November24Contents = "2ED0191509D9EAA1544296EB22086A74988FC7E88023AEB245748FDDF698C937";
        private const string Package6357App = "3FAF2E19AC473CFFEE6B2B27199BD922B5AEDEB3C9F5B7C73F2F488F3824BBB3";
        private const string Package6357Cli = "2A1EC3F1DD463FD30224BE4C0C67D3FE83D3D863A3D7539CCAD366952436D2AA";
        private const string Package6357Contents = "94B32E777ACF2E4F174053C834AC1BF228041ADA508F8159E3515C449165D84B";
        private const string Package13983App = "3A79FD7B59256A5C82AB449AEB5CB665D075BE007621EE62A500B40F9097B612";
        private const string Package13983Cli = "6C6B97A54DB72D435DAD217F7A428ADD2B40318F4CB077409AD1945BD7923541";
        private const string Package13983Contents = "5B2F6BEFEAD9CE94B2E99E7D776B1BB257FE3604A75251E30E79DB4702E84F1A";
        private const long Package13983WebviewLength = 374771629;
        private const string Package13983WebviewSha256 = "5609FFC31BE92C3FEA3193BEC625386595BDB74B84C48916C096D6EBE191C578";
        private const string Package5006App = "33DC692B8DED1802738E2FA3C439052C5D319F04492CF142D1E09A39136738AC";
        private const string Package5006Cli = "C1EF067DED4F73A84D01BEF762949B2003E0D69A12D08397B362B343C199D20A";
        private const string Package5006Contents = "E508BDFD22FC40E7208FC817CE36F7584287D3322F1B8BD88DE4F5F735ED5099";
        private const long Package5006WebviewLength = 372413192;
        private const string Package5006WebviewSha256 = "8B134F495F406732C14870888991317C06739DF93534D17987A3DC7B5521901F";
        private static readonly byte[] PngSignature = { 137, 80, 78, 71, 13, 10, 26, 10 };

        internal static bool Matches(Stream archive, string archivePath, DesktopPackageTarget target, bool allowLocalWorkOnly)
        {
            if (String.IsNullOrEmpty(target.PackageFullName) || String.IsNullOrEmpty(target.CliExecutable))
                return false;
            string app = FileDigest(target.AppExecutable);
            if (app != ReviewedApp && app != November20App &&
                !(allowLocalWorkOnly && (app == November21App || app == November21StoreUpdateApp || app == November24App ||
                    app == Package6357App || app == Package13983App || app == Package5006App))) return false;
            string cli = FileDigest(target.CliExecutable);
            string expected = ExpectedContents(app, cli, allowLocalWorkOnly);
            if (expected == null || Fingerprint(archive, archivePath + ".unpacked") != expected) return false;
            if (app == Package13983App)
                return MatchesSplitWebview(archivePath, Package13983WebviewLength, Package13983WebviewSha256);
            if (app == Package5006App)
                return MatchesSplitWebview(archivePath, Package5006WebviewLength, Package5006WebviewSha256);
            return true;
        }

        internal static string ExpectedContents(string app, string cli, bool allowLocalWorkOnly = false)
        {
            if (app == ReviewedApp && cli == ReviewedCli) return ReviewedContents;
            if (app == November20App && cli == November20Cli) return November20Contents;
            if (allowLocalWorkOnly && app == November21App && cli == November21Cli) return November21Contents;
            if (allowLocalWorkOnly && app == November21StoreUpdateApp && cli == November21StoreUpdateCli) return November21StoreUpdateContents;
            if (allowLocalWorkOnly && app == November24App && cli == November24Cli) return November24Contents;
            if (allowLocalWorkOnly && app == Package6357App && cli == Package6357Cli) return Package6357Contents;
            if (allowLocalWorkOnly && app == Package13983App && cli == Package13983Cli) return Package13983Contents;
            if (allowLocalWorkOnly && app == Package5006App && cli == Package5006Cli) return Package5006Contents;
            return null;
        }

        internal static bool MatchesSplitWebview(string archivePath, long expectedLength, string expectedDigest)
        {
            string webview = Path.Combine(Path.GetDirectoryName(archivePath), "webview.asar");
            if (!File.Exists(webview)) return false;
            using (var stream = OpenRegularFile(webview))
            using (var sha = SHA256.Create())
                return stream.Length == expectedLength && Hex(sha.ComputeHash(stream)) == expectedDigest;
        }

        internal static string Fingerprint(Stream archive, string unpackedRoot)
        {
            const int maxHeader = 16 * 1024 * 1024;
            if (archive.Length > 1024L * 1024 * 1024) throw InvalidArchive();
            archive.Position = 0;
            using (var reader = new BinaryReader(archive, Encoding.UTF8, true))
            {
                int first = reader.ReadInt32();
                int headerSize = reader.ReadInt32();
                int headerPayload = reader.ReadInt32();
                int jsonSize = reader.ReadInt32();
                if (first != 4 || headerSize < 8 || headerSize > maxHeader || headerSize + 8L > archive.Length ||
                    headerPayload != headerSize - 4 || jsonSize <= 0 || jsonSize > headerSize - 8 ||
                    headerSize - 8 - jsonSize > 3) throw InvalidArchive();

                var serializer = new JavaScriptSerializer { MaxJsonLength = maxHeader, RecursionLimit = 96 };
                var utf8 = new UTF8Encoding(false, true);
                var root = serializer.Deserialize<Dictionary<string, object>>(utf8.GetString(reader.ReadBytes(jsonSize)));
                if (root == null || root.Count != 1) throw InvalidArchive();
                long data = headerSize + 8L;
                var entries = new List<Entry>();
                ReadEntries(Json.Map(root, "files"), "", entries);

                // ASAR may deduplicate identical ranges. Reject partial overlaps and hidden trailing data.
                long end = data;
                var ranges = entries.Where(item => item.Offset >= 0 && item.Size > 0)
                    .Select(item => new { item.Offset, item.Size }).Distinct().OrderBy(range => range.Offset);
                foreach (var range in ranges)
                {
                    if (range.Offset != end - data || range.Size > archive.Length - end) throw InvalidArchive();
                    end += range.Size;
                }
                if (end != archive.Length || entries.Any(item => item.Offset > archive.Length - data)) throw InvalidArchive();

                using (var records = new MemoryStream())
                using (var writer = new BinaryWriter(records, utf8, true))
                using (var sha = SHA256.Create())
                {
                    var buffer = new byte[65536];
                    foreach (var entry in entries)
                    {
                        writer.Write(entry.Path);
                        writer.Write(entry.Offset < 0);
                        if (entry.Path.EndsWith("/", StringComparison.Ordinal)) continue;
                        if (entry.Offset >= 0)
                        {
                            archive.Position = data + entry.Offset;
                            bool png = entry.Path.StartsWith("webview/assets/", StringComparison.Ordinal) &&
                                entry.Path.EndsWith(".png", StringComparison.OrdinalIgnoreCase) &&
                                entry.Size >= PngSignature.Length && entry.Size <= 16 * 1024 * 1024 &&
                                reader.ReadBytes(PngSignature.Length).SequenceEqual(PngSignature);
                            writer.Write(png);
                            if (png) continue;
                            writer.Write(entry.Integrity);
                            archive.Position = data + entry.Offset;
                            writer.Write(HashEntry(archive, entry.Size, sha, buffer));
                        }
                        else
                        {
                            string path = Path.Combine(unpackedRoot, entry.Path.Replace('/', Path.DirectorySeparatorChar));
                            using (var file = OpenRegularFile(path))
                            {
                                // The Store signs unpacked native binaries after ASAR records their original sizes.
                                if (file.Length > 64 * 1024 * 1024) throw InvalidArchive();
                                writer.Write(entry.Size);
                                writer.Write(entry.Integrity);
                                writer.Write(HashEntry(file, file.Length, sha, buffer));
                            }
                        }
                    }
                    writer.Flush();
                    records.Position = 0;
                    sha.Initialize();
                    return Hex(sha.ComputeHash(records));
                }
            }
        }

        private sealed class Entry
        {
            internal string Path;
            internal string Integrity;
            internal long Offset, Size;
        }

        private static void ReadEntries(Dictionary<string, object> files, string parent, List<Entry> entries)
        {
            if (files == null) throw InvalidArchive();
            var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var file in files)
            {
                if (entries.Count >= 40000 || !names.Add(file.Key) || String.IsNullOrEmpty(file.Key) ||
                    file.Key == "." || file.Key.EndsWith(".", StringComparison.Ordinal) ||
                    file.Key.EndsWith(" ", StringComparison.Ordinal) ||
                    file.Key.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) throw InvalidArchive();
                var metadata = file.Value as Dictionary<string, object>;
                if (metadata == null) throw InvalidArchive();
                string path = parent + file.Key;
                if (metadata.ContainsKey("files"))
                {
                    if (metadata.Count != 1) throw InvalidArchive();
                    entries.Add(new Entry { Path = path + "/", Offset = -1 });
                    ReadEntries(Json.Map(metadata, "files"), path + "/", entries);
                    continue;
                }
                object sizeValue, unpacked;
                if (metadata.Count != 3 || Json.Map(metadata, "integrity") == null ||
                    !metadata.TryGetValue("size", out sizeValue) || !(sizeValue is int) || (int)sizeValue < 0) throw InvalidArchive();
                long offset;
                if (metadata.TryGetValue("unpacked", out unpacked))
                {
                    if (!Object.Equals(unpacked, true)) throw InvalidArchive();
                    offset = -1;
                }
                else if (!Int64.TryParse(Json.Str(metadata, "offset"), NumberStyles.None, CultureInfo.InvariantCulture, out offset))
                    throw InvalidArchive();
                entries.Add(new Entry { Path = path, Offset = offset, Size = (int)sizeValue,
                    Integrity = Json.Encode(Json.Map(metadata, "integrity")) });
            }
        }

        private static byte[] HashEntry(Stream stream, long size, SHA256 sha, byte[] buffer)
        {
            sha.Initialize();
            while (size != 0)
            {
                int read = stream.Read(buffer, 0, (int)Math.Min(size, buffer.Length));
                if (read == 0) throw InvalidArchive();
                sha.TransformBlock(buffer, 0, read, null, 0);
                size -= read;
            }
            sha.TransformFinalBlock(new byte[0], 0, 0);
            return sha.Hash;
        }

        private static FileStream OpenRegularFile(string path)
        {
            ManagedBridge.EnsureNoReparsePoint(Path.GetDirectoryName(path));
            if ((File.GetAttributes(path) & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0)
                throw InvalidArchive();
            return new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        }

        private static string FileDigest(string path)
        {
            using (var stream = OpenRegularFile(path))
            using (var sha = SHA256.Create()) return Hex(sha.ComputeHash(stream));
        }

        private static string Hex(byte[] digest) { return BitConverter.ToString(digest).Replace("-", ""); }
        private static IOException InvalidArchive() { return new IOException("Unknown desktop archive layout."); }
    }
}
