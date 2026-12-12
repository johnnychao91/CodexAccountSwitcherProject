using System;
using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;

namespace CodexAccountSwitcher
{
    internal static class RosterUpdateTests
    {
        private static void Assert(bool ok) { if (!ok) throw new Exception("Update assertion failed"); }
        private static void Reject(Action action)
        {
            try { action(); }
            catch (InvalidDataException) { return; }
            catch (CryptographicException) { return; }
            throw new Exception("Unsafe update accepted");
        }

        private static MemoryStream Package(string extra, bool incomplete)
        {
            var stream = new MemoryStream();
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Create, true))
            {
                foreach (string file in RosterUpdate.Required)
                {
                    if (incomplete && file == "Setup-Roster.cmd") continue;
                    using (var entry = zip.CreateEntry(file).Open()) entry.WriteByte(42);
                }
                if (extra != null)
                {
                    var item = zip.CreateEntry(extra);
                    if (extra == "link") item.ExternalAttributes = unchecked((int)0xa0000000);
                    using (var entry = item.Open()) entry.WriteByte(42);
                }
            }
            return stream;
        }

        private static string Sign(RSA rsa, MemoryStream file, string version)
        {
            string hash;
            using (var sha = SHA256.Create())
                hash = BitConverter.ToString(sha.ComputeHash(file.ToArray())).Replace("-", "").ToLowerInvariant();
            var data = Encoding.UTF8.GetBytes(version + "\n" + hash + "\n" + file.Length.ToString(System.Globalization.CultureInfo.InvariantCulture));
            var signature = rsa.SignData(data, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1);
            return Json.Encode(new { version = version, sha256 = hash, size = file.Length, signature = Convert.ToBase64String(signature) });
        }

        internal static void Register(Action<string, Action> test, string root)
        {
            test("Roster update accepts only canonical numeric versions", delegate
            {
                foreach (string value in new[] { "1.2", "1.2.3.4", "01.2.3", "v2.0.0", "1.2.3\n", "1.2.-3", "2.0.0-beta", "9999999999.0.1" })
                    Reject(() => RosterUpdate.ParseVersion(value));
                Assert(RosterUpdate.ParseVersion("1.10.0") > RosterUpdate.ParseVersion("1.9.9"));
            });
            test("Roster update checks signature, freshness, hash and staged installation", delegate
            {
                var current = new Version(1, 9, 9);
                string dir = Path.Combine(root, "updates");
                using (var rsa = new RSACryptoServiceProvider(2048, new CspParameters(24) { Flags = CspProviderFlags.CreateEphemeralKey }))
                using (var file = Package("extra.txt", false))
                {
                    rsa.PersistKeyInCsp = false;
                    string key = rsa.ToXmlString(false);
                    string json = Sign(rsa, file, "1.10.0");
                    var update = RosterUpdate.Verify(json, key, current);
                    Assert(RosterUpdate.Verify(json, key, update.Target) == null);
                    Reject(() => RosterUpdate.Verify(json, key, new Version(2, 0, 0)));
                    Reject(() => RosterUpdate.Verify(json.Replace("1.10.0", "1.11.0"), key, current));
                    Reject(() => RosterUpdate.Verify(json.Replace("\"size\":" + file.Length, "\"size\":134217729"), key, current));
                    using (var broken = new MemoryStream(file.ToArray()))
                    {
                        broken.WriteByte(0);
                        Reject(() => update.Install(broken, dir));
                    }
                    Assert(!Directory.Exists(dir));
                    update.Install(file, dir);
                    string previous = RosterUpdate.FindNewer(dir, current);
                    Assert(previous == Path.Combine(dir, "versions", "1.10.0", "CodexRoster.exe"));
                    Assert(File.ReadAllText(Path.Combine(Path.GetDirectoryName(previous), "extra.txt")) == "*");
                    Assert(RosterUpdate.FindNewer(dir, update.Target) == null);
                    Reject(() => update.Install(file, dir));
                    // Advertise an oversized first member without allocating its claimed length.
                    byte[] inflated = file.ToArray();
                    int central = BitConverter.ToInt32(inflated, inflated.Length - 6);
                    BitConverter.GetBytes(536870913).CopyTo(inflated, central + 24);
                    using (var large = new MemoryStream(inflated))
                    {
                        var next = RosterUpdate.Verify(Sign(rsa, large, "2.0.0"), key, current);
                        Reject(() => next.Install(large, dir));
                    }
                    foreach (string bad in new[] { "../escape", @"a\..\escape", "/absolute", "C:" + "/escape", "x:stream",
                        "CODEXROSTER.EXE", "con.txt", "name.", "link", null })
                    {
                        using (var invalid = Package(bad, bad == null))
                        {
                            var next = RosterUpdate.Verify(Sign(rsa, invalid, "2.0.0"), key, current);
                            Reject(() => next.Install(invalid, dir));
                            Assert(RosterUpdate.FindNewer(dir, current) == previous);
                            Assert(Directory.GetFileSystemEntries(Path.Combine(dir, "versions")).Length == 1);
                        }
                    }
                    RosterUpdate.Verify(Sign(rsa, file, "2.0.0"), key, current).Install(file, dir);
                    Assert(File.Exists(previous) && RosterUpdate.FindNewer(dir, current) != previous);
                }
            });
        }
    }
}
