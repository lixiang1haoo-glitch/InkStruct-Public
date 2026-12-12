using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyProduct("InkStruct")]
[assembly: AssemblyTitle("InkStruct Windows x64")]
internal static class Setup {
    const string Title = "InkStruct " + Release.Version;
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\InkStruct";
    const string SideKey = Key + "-0.2.22";
    const string Classes = @"Software\Classes\";
    static RegistryKey user;
    static string side = null, menu;
    static bool silent, isolated;
    static string root, shortcut, fonts;
    static readonly Dictionary<string, string> files = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

    static Stream Resource(string name) {
        return Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
    }

    static string Hash(Stream stream) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static string Digest(string path) {
        using (var input = File.OpenRead(path)) return Hash(input);
    }

    static void ReadManifest(Stream manifest, Dictionary<string, string> entries) {
        using (var reader = new StreamReader(manifest)) {
            string line;
            while ((line = reader.ReadLine()) != null) {
                if (line.Length < 66 || line[64] != ' ' || !line.Take(64).All(Uri.IsHexDigit))
                    throw new IOException("安装清单无效。");
                string name = line.Substring(65);
                if (name.IndexOfAny(new [] {'\\', ':'}) >= 0 ||
                    name.Split('/').Any(p => p == "" || p == "." || p == ".." || p.EndsWith(".") || p.EndsWith(" ")))
                    throw new IOException("安装清单路径无效。");
                entries.Add(name, line.Substring(0,64));
            }
        }
    }

    static string Target(string relative) { return Target(root, relative); }

    static string Target(string root, string relative) {
        string path = Path.GetFullPath(Path.Combine(root, relative));
        if (!path.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase))
            throw new IOException("安装路径无效。");
        for (string d = path; d.Length >= root.Length; d = Path.GetDirectoryName(d)) {
            if ((Directory.Exists(d) || File.Exists(d)) && (File.GetAttributes(d) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("目标含有链接，已停止操作。");
        }
        return path;
    }

    static bool Busy(string directory) {
        foreach (string name in new [] {"InkStruct", "InkStructTool"})
            foreach (Process p in Process.GetProcessesByName(name)) {
                using (p) {
                    try {
                        if (!p.HasExited && String.Equals(p.MainModule.FileName, Target(directory, name + ".exe"),
                                                          StringComparison.OrdinalIgnoreCase)) return true;
                    } catch (InvalidOperationException) { if (!p.HasExited) return true; }
                }
            }
        return false;
    }

    static bool OwnedLink(string path, string directory) {
        if (!File.Exists(path) || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return false;
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(path);
        return String.Equals((string)link.TargetPath, Target(directory, "InkStruct.exe"), StringComparison.OrdinalIgnoreCase);
    }

    [System.Runtime.InteropServices.DllImport("advapi32.dll", CharSet=System.Runtime.InteropServices.CharSet.Unicode)]
    static extern int RegLoadAppKey(string file, out Microsoft.Win32.SafeHandles.SafeRegistryHandle handle,
                                    int access, int options, int reserved);

    [System.Runtime.InteropServices.DllImport("shell32.dll")]
    static extern void SHChangeNotify(int eventId, int flags, IntPtr item1, IntPtr item2);

    // All writes, including the verification runs, share the same registry code.
    static RegistryKey UserRegistry(string parent) {
        if (!isolated) return Registry.CurrentUser;
        Microsoft.Win32.SafeHandles.SafeRegistryHandle handle;
        if (RegLoadAppKey(Path.Combine(parent, "isolated-registry.hiv"), out handle, 0xF003F, 0, 0) != 0)
            throw new IOException("无法使用隔离注册表。");
        return RegistryKey.FromHandle(handle, RegistryView.Registry64);
    }

    static string Get(string path, string name) {
        using (var key = user.OpenSubKey(path))
            return key == null ? null : key.GetValue(name) as string;
    }

    static void DeleteEmpty(string path) {
        using (var key = user.OpenSubKey(path))
            if (key == null || key.SubKeyCount != 0 || key.ValueCount != 0) return;
        user.DeleteSubKey(path, false);
    }

    static readonly string[][] Formats = {
        new [] {".inkdoc", "InkStruct.Document", "InkStruct 排版文档"},
        new [] {".inkdraw", "InkStruct.Drawing", "InkStruct 绘图"},
        new [] {".inkreview", "InkStruct.Review", "InkStruct 评价项目"},
        new [] {".inktable", "InkStruct.Table", "InkStruct 旧表格项目"}
    };

    static string Command { get { return "\"" + Target("InkStruct.exe") + "\" \"%1\""; } }

    static bool Same(string left, string right) {
        return String.Equals(left, right, StringComparison.OrdinalIgnoreCase);
    }

    static void RemoveEmptyDirectories(string directory, IEnumerable<string> entries) {
        var dirs = new HashSet<string>();
        foreach (string name in entries)
            for (string d = Path.GetDirectoryName(Target(directory, name)); d.Length >= directory.Length; d = Path.GetDirectoryName(d))
                dirs.Add(d);
        foreach (string d in dirs.OrderByDescending(x => x.Length))
            if (Directory.Exists(d) && !Directory.EnumerateFileSystemEntries(d).Any()) Directory.Delete(d);
    }

#if UNINSTALL
    static void Remove() {
        foreach (var pair in files) {
            string path = Target(pair.Key);
            if (File.Exists(path) && Digest(path) == pair.Value) File.Delete(path);
        }
        if (OwnedLink(shortcut, root)) File.Delete(shortcut);
        if (OwnedLink(menu, root)) File.Delete(menu);
        if (Same(Get(Key, "InstallLocation"), root)) {
            foreach (var fmt in Formats) {
                string extension = Classes + fmt[0], prog = Classes + fmt[1];
                if (!Same(Get(prog + @"\shell\open\command", ""), Command)) continue;
                if (Get(extension, "") == fmt[1])
                    using (var ext = user.OpenSubKey(extension, true)) ext.DeleteValue("", false);
                using (var open = user.OpenSubKey(extension + @"\OpenWithProgids", true))
                    if (open != null) open.DeleteValue(fmt[1], false);
                DeleteEmpty(extension + @"\OpenWithProgids");
                DeleteEmpty(extension);
                user.DeleteSubKeyTree(prog, false);
            }
            user.DeleteSubKey(Key, false);
            if (!isolated) SHChangeNotify(0x08000000, 0, IntPtr.Zero, IntPtr.Zero);
        }
        // A running Windows image is locked for deletion. Leave only this helper in Temp.
        File.Move(Application.ExecutablePath, Path.Combine(Path.GetTempPath(), Guid.NewGuid() + ".tmp"));
        RemoveEmptyDirectories(root, files.Keys);
    }
#else
    // For each subsequent release append the verified previous installer-build.json
    // managed.uninstaller_sha256 here. A user-writable manifest alone is never trusted.
    const string SideHash = "e82f81e1719991a7e5858976f2fb17a5bca56f7a1aaab5dac11c093bf45f8295";
    static readonly HashSet<string> ManagedReleases = new HashSet<string> {
        SideHash, // 0.2.22
        "911f9dee85c71ae1c0989532bad151edff3c57c55dd9dcd347e6814daa44f3dd", // 0.2.23
        "6040f6cb27ea7ffd682aa49863a1b2d140d709c27eab1d2daf8b50578d48a682", // 0.2.24
        "dbe459db5a5f85e57a6ee965ed4f4b4515aed9ea5a1c624133bd34c56b51d83f", // 0.2.25
    };
    static readonly Dictionary<string, string> old = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

    static void ReadVerifiedHelper(string path, string expected, Dictionary<string, string> entries) {
        if (new FileInfo(path).Length > 16 * 1024 * 1024) throw new IOException("旧版卸载程序大小异常。");
        byte[] image = File.ReadAllBytes(path);
        if (!ManagedReleases.Contains(expected) || Hash(new MemoryStream(image)) != expected)
            throw new IOException("旧版卸载程序已修改，无法核验旧文件。");
        // Reflection-only reads the exact verified bytes without executing any code.
        var assembly = Assembly.ReflectionOnlyLoad(image);
        ReadManifest(assembly.GetManifestResourceStream("manifest"), entries);
        entries.Add("Uninstall.exe", expected);
    }

    static void CheckPrevious(string path) {
        string location = Get(Key, "InstallLocation");
        if (location != null && !Same(location, root))
            throw new IOException("已登记的 InkStruct 安装目录不同，请先检查。\n" + location);
        if (!File.Exists(path)) return;
        string hash = Digest(path);
        if (hash == files["Uninstall.exe"]) {
            foreach (var pair in files) old.Add(pair.Key, pair.Value);
        } else if (ManagedReleases.Contains(hash)) {
            ReadVerifiedHelper(path, hash, old);
        } else {
            ReadManifest(Resource("legacy"), old);
            if (old["Uninstall.exe"] != hash)
                throw new IOException("旧版安装清单无法核验，未覆盖任何文件。\n" + path);
        }
    }

    static Dictionary<string, string> SideFiles() {
        var entries = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        if (side == null) return entries;
        string helper = Target(side, "Uninstall.exe");
        if (File.Exists(helper)) ReadVerifiedHelper(helper, SideHash, entries);
        return entries;
    }

    static void SetValue(Stack<Action> undo, string path, string name, object value) {
        using (var key = user.CreateSubKey(path)) {
            object before = key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
            if (object.Equals(before, value)) return;
            RegistryValueKind kind = before == null ? RegistryValueKind.Unknown : key.GetValueKind(name);
            undo.Push(delegate {
                using (var original = user.CreateSubKey(path)) {
                    if (before == null) original.DeleteValue(name, false);
                    else original.SetValue(name, before, kind);
                }
                DeleteEmpty(path);
            });
            key.SetValue(name, value);
        }
    }

    static void Register(string uninstaller, bool retire) {
        var undo = new Stack<Action>();
        try {
            SetValue(undo, Key, "DisplayName", "InkStruct");
            SetValue(undo, Key, "DisplayVersion", Release.Version);
            SetValue(undo, Key, "InstallLocation", root);
            SetValue(undo, Key, "DisplayIcon", Target("InkStruct.exe"));
            SetValue(undo, Key, "UninstallString", "\"" + uninstaller + "\"");
            SetValue(undo, Key, "NoModify", 1);
            SetValue(undo, Key, "NoRepair", 1);
            foreach (var fmt in Formats) {
                string extension = Classes + fmt[0], prog = Classes + fmt[1];
                SetValue(undo, prog, "", fmt[2]);
                SetValue(undo, prog + @"\DefaultIcon", "", "\"" + Target("InkStruct.exe") + "\",0");
                SetValue(undo, prog + @"\shell\open\command", "", Command);
                SetValue(undo, extension + @"\OpenWithProgids", fmt[1], "");
                string current = Get(extension, "");
                if (!isolated && current == null)
                    using (var merged = Registry.ClassesRoot.OpenSubKey(fmt[0]))
                        if (merged != null) current = merged.GetValue("") as string;
                if (String.IsNullOrEmpty(current)) SetValue(undo, extension, "", fmt[1]);
            }
            if (retire && Same(Get(SideKey, "InstallLocation"), side) && Get(SideKey, "DisplayVersion") == "0.2.22")
                user.DeleteSubKey(SideKey, false);
        } catch {
            while (undo.Count != 0) undo.Pop()();
            throw;
        }
        if (!isolated) SHChangeNotify(0x08000000, 0, IntPtr.Zero, IntPtr.Zero);
    }

    static void Install() {
        string uninstaller = Target("Uninstall.exe");
        using (var un = Resource("uninstall")) files.Add("Uninstall.exe", Hash(un));
        CheckPrevious(uninstaller);
        var retired = SideFiles();
        var replace = new List<string>();
        foreach (string name in files.Keys.Union(old.Keys, StringComparer.OrdinalIgnoreCase)) {
            string path = Target(name);
            if (!File.Exists(path)) continue;
            string before, after;
            bool managed = old.TryGetValue(name, out before);
            bool needed = files.TryGetValue(name, out after);
            // A retired, edited file belongs to the user and survives the upgrade.
            string current = Digest(path);
            if (!managed || current != before) {
                if (!needed) continue;
                throw new IOException("已有同名文件或文件已修改，请先核对文件。\n" + path);
            }
            if (before != after) replace.Add(name);
        }

        var added = new List<string>();
        var backups = new Dictionary<string, string>();
        string backup = Target(".upgrade-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(backup);
        bool committed = false;
        try {
            using (var payload = Resource("payload")) {
                if (Hash(payload) != Release.Hash) throw new IOException("安装包校验失败。");
                payload.Position = 0;
                foreach (string name in replace) {
                    string path = Target(name);
                    if (Digest(path) != old[name]) throw new IOException("安装过程中目标文件已变更。");
                    Backup(path, backup, backups);
                }
                using (var zip = new ZipArchive(payload, ZipArchiveMode.Read)) {
                    foreach (var entry in zip.Entries) {
                        string name = entry.FullName.Substring("InkStruct/".Length);
                        using (var input = entry.Open()) Write(name, input, added);
                    }
                }
            }
            using (var un = Resource("uninstall")) Write("Uninstall.exe", un, added);
            var info = new ProcessStartInfo(Target("InkStruct.exe"), "--install-reference-font \"" + fonts + "\"");
            info.UseShellExecute = false;
            info.WorkingDirectory = root;
            using (var child = Process.Start(info)) {
                if (!child.WaitForExit(60000) || child.ExitCode != 0)
                    throw new IOException("参考字体安装失败。请检查 Microsoft Visual C++ x64 运行库。");
            }
            foreach (var entry in retired) {
                string obsolete = Target(side, entry.Key);
                if (File.Exists(obsolete) && Digest(obsolete) == entry.Value)
                    Backup(obsolete, backup, backups);
            }
            string desktop = Path.GetDirectoryName(shortcut);
            Directory.CreateDirectory(desktop);
            if (retired.Count != 0) {
                string prior = Path.Combine(desktop, "InkStruct 0.2.22.lnk");
                if (OwnedLink(prior, side)) Backup(prior, backup, backups);
            }
            if (OwnedLink(shortcut, root)) Backup(shortcut, backup, backups);
            if (!File.Exists(shortcut)) {
                dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
                dynamic link = shell.CreateShortcut(shortcut);
                link.TargetPath = Target("InkStruct.exe");
                link.WorkingDirectory = root;
                link.Description = Title;
                added.Add(shortcut);
                link.Save();
            }
            Register(uninstaller, retired.Count != 0);
            committed = true;
        } finally {
            if (!committed) {
                bool failed = false;
                foreach (string path in added) {
                    try { File.Delete(path); } catch (Exception) { failed = true; }
                }
                foreach (var pair in backups) {
                    try { File.Move(pair.Value, pair.Key); } catch (Exception) { failed = true; }
                }
                if (failed) throw new IOException("未能完整回滚，请保留备份目录。\n" + backup);
            }
            try {
                if (committed) foreach (string path in backups.Values) File.Delete(path);
                Directory.Delete(backup);
                if (committed && retired.Count != 0) RemoveEmptyDirectories(side, retired.Keys);
            } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }

    static void Backup(string path, string directory, Dictionary<string,string> backups) {
        string copy = Path.Combine(directory, backups.Count.ToString());
        File.Move(path, copy);
        backups.Add(path, copy);
    }

    static void Write(string name, Stream input, List<string> added) {
        string expected = files[name];
        string path = Target(name);
        if (File.Exists(path)) {
            if (Digest(path) != expected) throw new IOException("安装过程中目标文件已变更。");
            return;
        }
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write)) {
            added.Add(path);
            input.CopyTo(output);
        }
        if (Digest(path) != expected) throw new IOException("文件校验失败。\n" + name);
    }
#endif

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        silent = args.Contains("/S");
        isolated = args.Contains("/ISOLATED");
        try {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
#if UNINSTALL
            root = Path.GetDirectoryName(Application.ExecutablePath);
            string prompt = "卸载这个版本并保留文档、字体和个人设置？";
#else
            if (isolated) {
                int start = Array.FindIndex(args, a => a.StartsWith("/D=", StringComparison.OrdinalIgnoreCase));
                if (start < 0) throw new IOException("缺少隔离测试目录。");
                root = Path.GetFullPath(String.Join(" ", args.Skip(start)).Substring(3));
            } else root = Path.Combine(local, "Programs", "InkStruct");
            if (Same(Path.GetFileName(root), "InkStruct"))
                side = Path.Combine(Path.GetDirectoryName(root), "InkStruct-0.2.22");
            string prompt = File.Exists(Target("Uninstall.exe")) || side != null && File.Exists(Target(side, "Uninstall.exe"))
                ? "在原安装目录更新 InkStruct 和桌面快捷方式？\n\n保留个人文件、字体和设置。"
                : "为当前用户安装 InkStruct 并创建桌面快捷方式？";
#endif
            string parent = Path.GetDirectoryName(root);
            menu = Path.Combine(isolated ? Path.Combine(parent, "isolated-menu") :
                Environment.GetFolderPath(Environment.SpecialFolder.Programs), "InkStruct.lnk");
            shortcut = isolated ? Path.Combine(parent, "isolated-desktop", "InkStruct.lnk") :
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "InkStruct.lnk");
            fonts = isolated ? Path.Combine(parent, "isolated-workspace", "fonts") :
                Path.Combine(local, "InkStruct", "workspace", "fonts");
            if (!silent && MessageBox.Show(prompt + "\n\n" + root, Title, MessageBoxButtons.OKCancel,
                                           MessageBoxIcon.Question) != DialogResult.OK) return 1;
            if (Busy(root) || side != null && Busy(side)) {
                if (!silent) MessageBox.Show("请先保存并关闭此目录下的 InkStruct 和后台作业。", Title);
                return 12;
            }
            user = UserRegistry(parent);
            ReadManifest(Resource("manifest"), files);
#if UNINSTALL
            Remove();
            if (!silent) MessageBox.Show("卸载完成。个人数据已保留。", Title);
#else
            Install();
            if (!silent && MessageBox.Show("安装完成。现在打开 InkStruct？", Title, MessageBoxButtons.YesNo)
                           == DialogResult.Yes) Process.Start(Target("InkStruct.exe"));
#endif
            return 0;
        } catch (Exception error) {
            if (!silent) MessageBox.Show(error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            else Console.Error.WriteLine(error);
            return 2;
        } finally { if (user != null && isolated) user.Dispose(); }
    }
}
