using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

namespace ChronoCutLauncher
{
    static class Program
    {
        [STAThread]
        static void Main()
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string pythonw = Path.Combine(baseDir, ".venv", "Scripts", "pythonw.exe");
            string script = Path.Combine(baseDir, "desktop_app.py");
            string setupBat = Path.Combine(baseDir, "KURULUM.bat");

            // Detect launching directly from inside a ZIP preview temp directory
            string tempDir = Path.GetTempPath().TrimEnd(Path.DirectorySeparatorChar);
            if (baseDir.StartsWith(tempDir, StringComparison.OrdinalIgnoreCase) && !File.Exists(pythonw))
            {
                MessageBox.Show(
                    "ZIP dosyasının içinden doğrudan açılamaz!\n\n" +
                    "Lütfen önce ZIP'i bir klasöre çıkartın (ör: C:\\ChronoCut),\n" +
                    "ardından o klasördeki ChronoCut.exe'ye çift tıklayın.",
                    "ChronoCut — ZIP'i Önce Çıkartın",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning
                );
                return;
            }

            // If extracted cleanly but .venv isn't installed yet, automatically run KURULUM.bat (no prompt!)
            if (!File.Exists(pythonw) && File.Exists(setupBat))
            {
                var setupPsi = new ProcessStartInfo
                {
                    FileName = setupBat,
                    WorkingDirectory = baseDir,
                    UseShellExecute = true
                };
                Process.Start(setupPsi);
                return;
            }

            if (!File.Exists(pythonw) || !File.Exists(script))
            {
                MessageBox.Show(
                    "ChronoCut dosyaları bulunamadı:\n" + baseDir +
                    "\n\nLütfen klasördeki KURULUM.bat dosyasını çalıştırın.",
                    "ChronoCut",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return;
            }

            var psi = new ProcessStartInfo
            {
                FileName = pythonw,
                Arguments = "\"" + script + "\"",
                WorkingDirectory = baseDir,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            Process.Start(psi);
        }
    }
}
