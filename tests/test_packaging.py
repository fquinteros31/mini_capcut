import importlib.util
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

PROJECT = Path(__file__).resolve().parents[1]
_archive_spec = importlib.util.spec_from_file_location("mvs_packaging_archive", PROJECT / "packaging" / "archive.py")
_archive_module = importlib.util.module_from_spec(_archive_spec)
_archive_spec.loader.exec_module(_archive_module)
make_archive = _archive_module.make_archive


class ReleaseCleanupPolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-dist-falsa-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def make_file(self, directory, name, content=b"contenido"):
        path = Path(directory) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def make_dist(self):
        dist = self.root / "dist"
        dist.mkdir()
        for version in ("0.12.0", "0.13.0", "0.14.0", "0.15.0"):
            for suffix in ("Portable.zip", "Source.zip", "Setup.exe"):
                self.make_file(dist, f"MiVideoStudio_{version}_{suffix}")
        self.make_file(dist, "notas.txt", b"archivo ajeno")
        self.make_file(dist, "MiVideoStudio_0.14.0_Otro.zip", "extensión no reconocida".encode("utf-8"))
        self.make_file(dist, "MiVideoStudio_0.13.0_Portable.zip.bak", b"respaldo ajeno")
        return dist

    def run_clean(self, dist, *arguments):
        if os.name != "nt":
            self.skipTest("La política de distribución usa PowerShell en Windows")
        script = PROJECT / "scripts" / "clean_release_artifacts.ps1"
        command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                   "-Dist", str(dist), *arguments]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=40)
        return result.returncode, (result.stdout or "") + (result.stderr or "")

    def test_preview_lists_only_older_artifacts_and_keeps_previous_installer(self):
        dist = self.make_dist()
        before = {path.name: path.read_bytes() for path in dist.iterdir()}
        code, output = self.run_clean(dist, "-Version", "0.14.0")
        self.assertEqual(code, 0, output)
        removable = {
            "MiVideoStudio_0.12.0_Portable.zip", "MiVideoStudio_0.12.0_Source.zip",
            "MiVideoStudio_0.12.0_Setup.exe", "MiVideoStudio_0.13.0_Portable.zip",
            "MiVideoStudio_0.13.0_Source.zip",
        }
        preserved = set(before) - removable
        for name in removable:
            self.assertIn(name, output)
        for name in preserved:
            self.assertNotIn(name, output)
        self.assertIn("Vista previa sin cambios", output)
        self.assertEqual({path.name: path.read_bytes() for path in dist.iterdir()}, before)

    def test_apply_removes_exact_list_and_preserves_current_newer_unrelated_and_installer(self):
        dist = self.make_dist()
        code, preview = self.run_clean(dist, "-Version", "0.14.0")
        self.assertEqual(code, 0, preview)
        code, output = self.run_clean(dist, "-Version", "0.14.0", "-Apply")
        self.assertEqual(code, 0, output)
        remaining = {path.name for path in dist.iterdir()}
        self.assertEqual(remaining, {
            "MiVideoStudio_0.13.0_Setup.exe",
            "MiVideoStudio_0.14.0_Portable.zip", "MiVideoStudio_0.14.0_Source.zip",
            "MiVideoStudio_0.14.0_Setup.exe",
            "MiVideoStudio_0.15.0_Portable.zip", "MiVideoStudio_0.15.0_Source.zip",
            "MiVideoStudio_0.15.0_Setup.exe",
            "notas.txt", "MiVideoStudio_0.14.0_Otro.zip",
            "MiVideoStudio_0.13.0_Portable.zip.bak",
        })
        for name in ("MiVideoStudio_0.12.0_Portable.zip", "MiVideoStudio_0.13.0_Source.zip"):
            self.assertIn(f"Paquete anterior eliminado: {name}", output)
        code, output = self.run_clean(dist, "-Version", "0.14.0", "-Apply")
        self.assertEqual(code, 0, output)
        self.assertIn("No hay paquetes anteriores", output)

    def test_missing_current_release_aborts_preview_without_deleting(self):
        dist = self.make_dist()
        (dist / "MiVideoStudio_0.14.0_Source.zip").unlink()
        before = {path.name for path in dist.iterdir()}
        code, output = self.run_clean(dist, "-Version", "0.14.0", "-Apply")
        self.assertNotEqual(code, 0)
        self.assertIn("Faltan paquetes", output)
        self.assertEqual({path.name for path in dist.iterdir()}, before)

    def test_verification_script_never_removes_dist_artifacts(self):
        text = (PROJECT / "scripts" / "verify_distribution.ps1").read_text(encoding="utf-8")
        self.assertNotIn("Clear-OlderReleaseArtifacts", text)
        self.assertNotIn("Remove-Item -LiteralPath $artifact", text)
        self.assertIn("clean_release_artifacts.ps1", text)
        cleanup = (PROJECT / "scripts" / "clean_release_artifacts.ps1").read_text(encoding="utf-8")
        self.assertIn("Get-OlderReleaseArtifacts", cleanup)
        self.assertIn("-Apply", cleanup)

    def test_packaging_review_keeps_data_and_includes_current_docs_and_notices(self):
        installer = (PROJECT / "packaging" / "installer.nsi").read_text(encoding="utf-8")
        self.assertIn("RequestExecutionLevel user", installer)
        self.assertIn('Delete "$INSTDIR\\traslado-actualizacion.md"', installer)
        self.assertNotIn('RMDir /r "$LOCALAPPDATA', installer)
        build = (PROJECT / "scripts" / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("docs\\traslado-actualizacion.md", build)
        notices = (PROJECT / "packaging" / "collect_notices.py").read_text(encoding="utf-8")
        self.assertIn("NOTICE_URLS", notices)
        self.assertIn("Python-LICENSE.txt", notices)
        for requirement in ("requirements.txt", "requirements-ai.txt", "requirements-build.txt"):
            for line in (PROJECT / requirement).read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.assertRegex(line, r"^[A-Za-z0-9_.-]+==[0-9][A-Za-z0-9_.+-]*$")
        licenses = (PROJECT / "LICENSES.md").read_text(encoding="utf-8")
        for name in ("PySide6", "FFmpeg", "Faster Whisper", "ONNX Runtime", "Pillow", "PyInstaller", "NSIS",
                     "NumPy", "setuptools"):
            self.assertIn(name, licenses)


class ArchiveContentTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-archivo-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write(self, base, relative, content=b"x"):
        path = Path(base) / Path(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_portable_archive_excludes_user_data_logs_settings_models_and_projects(self):
        bundle = self.root / "bundle"
        included = (
            "MiVideoStudio.exe", "version.txt", "_internal/base_library.zip",
            "components/ai-runtime/MiVideoStudioAI.exe", "avisos/Python-LICENSE.txt",
            "LICENSES.md", "CHANGELOG.md",
        )
        excluded = (
            "datos/components/settings.ini", "datos/components/models/model.bin",
            ".cache/logs/mi-video-studio.log", ".components/ffmpeg/bin/ffmpeg.exe",
            "logs/app.log", "settings.ini", "carpeta-de-modelos.txt", "proyecto.mvs",
            "proyectos/guion.mvs", "exports/video.mp4", "models/pesos.onnx",
            "__pycache__/app.pyc", "_internal/__pycache__/modulo.pyc",
        )
        for relative in included + excluded + ("portable.flag",):
            self.write(bundle, relative)
        destination = self.root / "portable.zip"
        make_archive(bundle, destination, True)
        with ZipFile(destination) as archive:
            names = archive.namelist()
            flag = archive.read("MiVideoStudio/portable.flag")
        self.assertEqual(names.count("MiVideoStudio/portable.flag"), 1)
        self.assertEqual(flag, b"Mi Video Studio\n")
        for relative in included:
            self.assertIn(f"MiVideoStudio/{relative}", set(names))
        for relative in excluded:
            self.assertNotIn(f"MiVideoStudio/{relative}", set(names))

    def test_source_archive_uses_allowlist_and_excludes_media_weights_logs_and_preferences(self):
        source = self.root / "source"
        allowed = (
            "README.md", "CHANGELOG.md", "LICENSES.md", "DEVELOPMENT.md", "AGENTS.md",
            "PLAN_MEJORAS.md", "PROJECT_STATE.md", "prompt.md", "Iniciar Mi Video Studio.cmd",
            "requirements.txt", "requirements-ai.txt", "requirements-build.txt", ".gitignore",
            "mi_video_studio/app.py", "mi_video_studio/models.py", "tests/test_app.py",
            "tests/prepare_ai_fixtures.ps1", "docs/diagnostico.md", "scripts/test.ps1",
            "scripts/release_names.ps1", "packaging/archive.py", "packaging/installer.nsi",
        )
        excluded = (
            "privado.txt", "notas.txt", ".env", "settings.ini", "carpeta-de-modelos.txt",
            "secreto.log", "proyecto.mvs", "mi_video_studio/settings.ini",
            "mi_video_studio/__pycache__/app.pyc", "mi_video_studio/app.log",
            "tests/__pycache__/test_app.pyc", "tests/fixture.mp4", "tests/foto.png",
            "tests/modelo.onnx", "tests/pesos.bin", "docs/manual.pdf", "docs/privado.env",
            "scripts/backup.zip", "packaging/installer.exe", ".cache/privado.txt",
            "datos/proyecto.mvs", "models/pesos.bin", "build/app.exe", "dist/app.zip",
        )
        for relative in allowed + excluded:
            self.write(source, relative)
        destination = self.root / "source.zip"
        make_archive(source, destination, False)
        with ZipFile(destination) as archive:
            names = set(archive.namelist())
        for relative in allowed:
            self.assertIn(f"MiVideoStudio_Source/{relative}", names)
        for relative in excluded:
            self.assertNotIn(f"MiVideoStudio_Source/{relative}", names)
        self.assertFalse(any("__pycache__" in name or name.endswith((".pyc", ".log", ".mvs"))
                             for name in names))


if __name__ == "__main__":
    unittest.main()
