// SPDX-License-Identifier: GPL-3.0-or-later
// Invokes parsing helpers only; never calls Program.Main or a real installer.
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;

internal static class ReleaseSecurityProbe
{
    static int Passed;
    static readonly List<string> Checks = new List<string>();
    static object Call(string name, params object[] values)
    {
        try { return typeof(Program).GetMethod(name, BindingFlags.Static | BindingFlags.NonPublic).Invoke(null, values); }
        catch (TargetInvocationException error) { throw error.InnerException; }
    }
    static void Set(string name, object value) { typeof(Program).GetField(name, BindingFlags.Static | BindingFlags.NonPublic).SetValue(null, value); }
    static void Check(bool valid, string name)
    {
        if (!valid) throw new Exception("Failed: " + name);
        Passed++; Checks.Add(name);
    }
    static void Reject(string name, Action action)
    {
        bool rejected = false;
        try { action(); } catch (Exception) { rejected = true; }
        Check(rejected, name);
    }
    static string Manifest(params string[] paths)
    {
        return new JavaScriptSerializer().Serialize(new { schema = 1, version = "1.1.0",
            files = paths.Select(p => new { path = p, size = 1, sha256 = new string('a', 64) }).ToArray() });
    }
    static string Hash(string path)
    {
        using (SHA256 hash = SHA256.Create()) return BitConverter.ToString(hash.ComputeHash(File.ReadAllBytes(path))).Replace("-", "").ToLowerInvariant();
    }
    static void BadZip(string root, string name, string[] names, bool link = false, bool large = false, bool badHash = false)
    {
        string work = Path.Combine(root, name), app = Path.Combine(work, "app");
        Directory.CreateDirectory(app);
        string sentinel = Path.Combine(app, "user.txt"); File.WriteAllText(sentinel, "preserve");
        string archivePath = Path.Combine(work, "delta.zip");
        using (ZipArchive archive = ZipFile.Open(archivePath, ZipArchiveMode.Create))
            for (int i = 0; i < names.Length; i++)
            {
                ZipArchiveEntry entry = archive.CreateEntry(names[i]);
                if (link && i == 0) entry.ExternalAttributes = unchecked((int)0xA1FF0000);
                using (Stream stream = entry.Open())
                {
                    byte[] data = large && i == 0 ? new byte[1024 * 1024 + 1] : Encoding.UTF8.GetBytes("{}");
                    stream.Write(data, 0, data.Length);
                }
            }
        Set("WorkDir", work); Set("AppDir", app); Set("BaseVersion", "1.0.0"); Set("TargetVersion", "1.1.0");
        Set("DeltaPath", archivePath); Set("DeltaSize", new FileInfo(archivePath).Length);
        Set("DeltaHash", badHash ? new string('0', 64) : Hash(archivePath));
        Reject(name, () => Call("ApplyDelta"));
        Check(File.ReadAllText(sentinel) == "preserve" && Directory.GetFiles(app).Length == 1, name + "-preserves-app");
        Check(!File.Exists(Path.Combine(work, "escaped.txt")) && !File.Exists(Path.Combine(root, "escaped.txt")), name + "-contained");
    }
    public static int Main(string[] args)
    {
        try
        {
            string root = Path.GetFullPath(args[0]); Directory.CreateDirectory(root);
            foreach (string path in new[] { "a.dll", "plugins/platforms/qwindows.dll", "data/read me.txt" })
                Check((string)Call("Relative", path) == path, "relative-allow-" + path);
            foreach (string path in new[] { "../escaped.txt", "/absolute", "a/../b", "a\\b", "C:drive", "data/file.", "AUX.txt", "COM².log", "a//b", "a\u0001b" })
                Reject("relative-reject-" + Checks.Count, () => Call("Relative", path));
            Check((string)Call("SafePath", root, "safe/file.txt") == Path.Combine(root, "safe", "file.txt"), "safe-root-contained");
            string original = "https://github.com/NCFXZ/QtPackageTool/releases/download/v1.1.0/QtPackageTool-Setup-x64.exe";
            foreach (string url in new[] { original, "https://release-assets.githubusercontent.com/asset?token=fixture", "https://objects.githubusercontent.com/asset" })
                Check((bool)Call("AllowedDownload", new Uri(url), original), "url-allow-" + Checks.Count);
            foreach (string url in new[] { "http://release-assets.githubusercontent.com/asset", "https://release-assets.githubusercontent.com.evil.invalid/asset", "https://user@objects.githubusercontent.com/asset", "https://objects.githubusercontent.com:444/asset", original + "?other=asset", "https://objects.githubusercontent.com/asset#fragment" })
                Check(!(bool)Call("AllowedDownload", new Uri(url), original), "url-reject-" + Checks.Count);
            using (MemoryStream output = new MemoryStream())
            { Call("CopyBounded", new MemoryStream(new byte[3]), output, (long)3); Check(output.Length == 3, "copy-exact"); }
            Reject("copy-overrun", () => Call("CopyBounded", new MemoryStream(new byte[3]), new MemoryStream(), (long)2));
            Reject("copy-truncation", () => Call("CopyBounded", new MemoryStream(new byte[3]), new MemoryStream(), (long)4));
            string manifest = Path.Combine(root, "manifest.json");
            File.WriteAllText(manifest, Manifest("QtPackageTool.exe"));
            Check(Call("ReadManifest", manifest) != null, "manifest-valid");
            foreach (string text in new[] { Manifest("QtPackageTool.exe", "../escaped.txt"), Manifest("QtPackageTool.exe", "qtpackagetool.EXE"),
                Manifest("QtPackageTool.exe", "a", "a/b"), Manifest("QtPackageTool.exe", "unins000.exe"),
                Manifest("QtPackageTool.exe").Replace("\"schema\":1", "\"schema\":true"),
                new string('[', 40) + "0" + new string(']', 40), new string(' ', 1024 * 1024 + 1) })
            { File.WriteAllText(manifest, text); Reject("manifest-reject-" + Checks.Count, () => Call("ReadManifest", manifest)); }
            File.WriteAllBytes(manifest, new byte[] { 0xff, 0xfe });
            Reject("manifest-invalid-utf8", () => Call("ReadManifest", manifest));
            string[] fixedNames = { "delta.json", "files.json", "installer.exe" };
            BadZip(root, "zip-traversal", new[] { "../escaped.txt", "files.json", "installer.exe" });
            BadZip(root, "zip-duplicate", new[] { "delta.json", "delta.json", "installer.exe" });
            BadZip(root, "zip-extra", new[] { "delta.json", "files.json", "installer.exe", "extra" });
            BadZip(root, "zip-link", fixedNames, link: true);
            BadZip(root, "zip-oversized-json", fixedNames, large: true);
            BadZip(root, "zip-invalid-json", fixedNames);
            BadZip(root, "zip-bad-hash", fixedNames, badHash: true);
            Console.WriteLine(new JavaScriptSerializer().Serialize(new { passed = Passed, checks = Checks }));
            return 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error); return 1; }
    }
}
