import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from mi_video_studio import local_updates
from mi_video_studio.local_updates import (UPDATE_FORMAT, UPDATE_MANIFEST, activate_local_update, installed_version,
                                            plan_local_update, recover_pending_update)
from mi_video_studio.media import Cancelled, MediaError


def make_junction(link, target):
    try:
        os.symlink(target, link, target_is_directory=True)
        if os.path.lexists(link):
            return
    except OSError:
        pass
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    if result.returncode != 0 or not os.path.lexists(link):
        raise unittest.SkipTest("El entorno no permite crear uniones para la prueba")


def remove_link(link):
    try:
        link.rmdir()
    except OSError:
        try:
            link.unlink()
        except OSError:
            pass


class LocalUpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-actualizacion-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def build_package(self, name="paquete", *, version="0.15.0", minimum="0.14.0", mode="portable",
                      kind="aplicacion", files=None, changes=("Mejoras de prueba", "Corrección local"),
                      manifest_extra=None):
        folder = self.root / name
        if folder.exists():
            import shutil
            shutil.rmtree(folder)
        folder.mkdir()
        contents = files if files is not None else {
            "version.txt": version.encode("ascii"),
            "programa.bin": b"programa nuevo",
            "_internal/componente.bin": b"componente nuevo",
        }
        records = []
        for relative, data in sorted(contents.items()):
            path = folder / Path(*relative.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            records.append({"path": relative, "size": len(data),
                            "sha256": hashlib.sha256(data).hexdigest()})
        manifest = {"format": UPDATE_FORMAT, "version": 1, "kind": kind, "mode": mode,
                    "new_version": version, "min_version": minimum, "changes": list(changes), "files": records}
        if manifest_extra:
            manifest.update(manifest_extra)
        (folder / UPDATE_MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return folder

    def build_target(self, name="app", *, version="0.14.0", mode="portable", data_folder="datos"):
        target = self.root / name
        target.mkdir()
        (target / "version.txt").write_text(version + "\n", encoding="ascii")
        (target / "programa.bin").write_bytes(b"programa anterior")
        (target / "_internal").mkdir()
        (target / "_internal" / "viejo.bin").write_bytes(b"archivo anterior")
        (target / "solo-anterior.bin").write_bytes(b"se conserva")
        if mode == "portable":
            (target / "portable.flag").write_text("Mi Video Studio\n", encoding="ascii")
            data_root = target / data_folder
        else:
            (target / "mvs-installed.flag").write_text("Mi Video Studio", encoding="ascii")
            data_root = self.root / f"datos-{name}"
        settings = data_root / "components" / "settings.ini"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text("[General]\nexport_encoder=libx264\n", encoding="utf-8")
        return target, data_root

    def interrupt_after_activation(self, plan, target, data_root):
        workspace = data_root / ".cache" / "updates"
        original_hash = local_updates._hash_file

        def crash(path, size, expected, cancel, advance=None, label=None):
            path = Path(path)
            if (path.is_relative_to(target)
                    and not any(part.startswith(".mvs-update-") for part in path.parts)
                    and any(workspace.glob("pending-*.json"))):
                raise SystemExit("corte simulado antes de confirmar")
            return original_hash(path, size, expected, cancel, advance, label)

        with patch("mi_video_studio.local_updates._hash_file", side_effect=crash):
            with self.assertRaises(SystemExit):
                activate_local_update(plan)
        markers = list(workspace.glob("pending-*.json"))
        self.assertEqual(len(markers), 1)
        return markers[0]

    def test_plan_shows_versions_changes_space_recovery_and_rejects_incompatible_or_mixed_modes(self):
        package = self.build_package()
        target, data_root = self.build_target()
        settings_path = data_root / "components" / "settings.ini"
        plan = plan_local_update(package, target, data_root=data_root)
        self.assertEqual((plan.previous_version, plan.new_version), ("0.14.0", "0.15.0"))
        self.assertEqual((plan.kind, plan.target_mode, plan.mode), ("aplicacion", "portable", "portable"))
        self.assertEqual(plan.changes, ("Mejoras de prueba", "Corrección local"))
        self.assertEqual(plan.total_bytes, len(b"0.15.0") + len(b"programa nuevo") + len(b"componente nuevo"))
        self.assertGreater(plan.backup_bytes, 0)
        self.assertGreaterEqual(plan.free_bytes, plan.required_bytes)
        self.assertEqual(plan.required_bytes, plan.total_bytes + plan.backup_bytes + settings_path.stat().st_size)
        self.assertIn("0.14.0", plan.recovery[0])
        self.assertIn("restaurarán automáticamente", plan.recovery[1])
        self.assertTrue(plan.settings_path == settings_path)
        self.assertTrue(plan.workspace.is_relative_to(data_root))

        installed, installed_data = self.build_target("instalada", mode="instalada")
        with self.assertRaisesRegex(MediaError, "copia distinta"):
            plan_local_update(package, installed, data_root=installed_data)
        with self.assertRaisesRegex(MediaError, "misma copia"):
            plan_local_update(package, target, data_root=self.root / "datos-ajenos")

        installed_package = self.build_package("paquete-instalada", mode="instalada")
        with self.assertRaisesRegex(MediaError, "datos fuera"):
            plan_local_update(installed_package, installed, data_root=installed / "datos")
        installed_plan = plan_local_update(installed_package, installed, data_root=installed_data)
        self.assertEqual(installed_plan.target_mode, "instalada")
        self.assertFalse(installed_plan.workspace.is_relative_to(installed))

        old_package = self.build_package("requiere-nueva", minimum="0.15.0")
        with self.assertRaisesRegex(MediaError, "requiere como mínimo"):
            plan_local_update(old_package, target, data_root=data_root)
        same_package = self.build_package("misma-version", version="0.14.0")
        with self.assertRaisesRegex(MediaError, "posterior"):
            plan_local_update(same_package, target, data_root=data_root)

        wrong_version = self.build_package("version-equivocada", files={
            "version.txt": b"0.15.0\n", "programa.bin": b"nuevo"})
        manifest_path = wrong_version / UPDATE_MANIFEST
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["new_version"] = "0.16.0"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "version.txt"):
            plan_local_update(wrong_version, target, data_root=data_root)

    def test_tampered_missing_extra_unsafe_package_and_space_fail_before_changes(self):
        package = self.build_package()
        target, data_root = self.build_target()
        original_version = installed_version(target)
        manifest_path = package / UPDATE_MANIFEST
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        changed = package / "programa.bin"
        original = changed.read_bytes()
        changed.write_bytes(b"X" * len(original))
        with self.assertRaisesRegex(MediaError, "huella"):
            plan_local_update(package, target, data_root=data_root)
        changed.write_bytes(original)

        extra = package / "extra.bin"
        extra.write_bytes(b"no declarado")
        with self.assertRaisesRegex(MediaError, "no declarados"):
            plan_local_update(package, target, data_root=data_root)
        extra.unlink()
        (package / "_internal" / "componente.bin").unlink()
        with self.assertRaisesRegex(MediaError, "no declarados"):
            plan_local_update(package, target, data_root=data_root)
        (package / "_internal" / "componente.bin").write_bytes(b"componente nuevo")

        broken = json.loads(json.dumps(manifest))
        broken["version"] = 2
        manifest_path.write_text(json.dumps(broken), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión incompatible"):
            plan_local_update(package, target, data_root=data_root)

        for unsafe in ("../fuera.txt", "datos/privado.txt", "portable.flag", ".mvs-update-x"):
            broken = json.loads(json.dumps(manifest))
            broken["files"][0]["path"] = unsafe
            manifest_path.write_text(json.dumps(broken), encoding="utf-8")
            with self.subTest(path=unsafe), self.assertRaises(MediaError):
                plan_local_update(package, target, data_root=data_root)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        from types import SimpleNamespace
        with patch("mi_video_studio.local_updates.shutil.disk_usage", return_value=SimpleNamespace(free=1)):
            with self.assertRaisesRegex(MediaError, "espacio suficiente"):
                plan_local_update(package, target, data_root=data_root)

        plan = plan_local_update(package, target, data_root=data_root)
        changed.write_bytes(b"Y" * len(original))
        with self.assertRaisesRegex(MediaError, "huella"):
            activate_local_update(plan)
        self.assertEqual(installed_version(target), original_version)
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa anterior")
        self.assertEqual(list((data_root / ".cache" / "updates").glob("pending-*.json")), [])
        self.assertEqual(list((data_root / ".cache" / "updates" / "backups").glob("*")), [])
        self.assertFalse((target / "nuevo.bin").exists())

    def test_activation_preserves_data_and_previous_version_backup_for_offline_start(self):
        package = self.build_package(files={
            "version.txt": b"0.15.0\n",
            "programa.bin": b"programa nuevo",
            "nuevo.bin": b"archivo nuevo",
        })
        target, data_root = self.build_target()
        settings = data_root / "components" / "settings.ini"
        settings_bytes = settings.read_bytes()
        plan = plan_local_update(package, target, data_root=data_root)
        result = activate_local_update(plan)
        self.assertEqual((result.previous_version, result.new_version), ("0.14.0", "0.15.0"))
        self.assertEqual(result.files, 3)
        self.assertEqual(result.changes, plan.changes)
        self.assertEqual(installed_version(target), "0.15.0")
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa nuevo")
        self.assertEqual((target / "nuevo.bin").read_bytes(), b"archivo nuevo")
        self.assertEqual((target / "solo-anterior.bin").read_bytes(), b"se conserva")
        self.assertEqual(settings.read_bytes(), settings_bytes)
        self.assertTrue(result.backup_directory.is_relative_to(data_root / ".cache" / "updates" / "backups"))
        self.assertEqual((result.backup_directory / "anterior" / "version.txt").read_text(encoding="ascii").strip(),
                         "0.14.0")
        self.assertEqual((result.backup_directory / "anterior" / "programa.bin").read_bytes(),
                         b"programa anterior")
        self.assertIsNotNone(result.config_backup)
        self.assertEqual(result.config_backup.read_bytes(), settings_bytes)
        self.assertEqual(list((data_root / ".cache" / "updates").glob("pending-*.json")), [])
        self.assertEqual(list(target.glob(".mvs-update-*")), [])

        # El arranque posterior no necesita red para comprobar versión y estado pendiente.
        with patch("urllib.request.urlopen", side_effect=AssertionError("El arranque no debe usar la red")):
            self.assertEqual(installed_version(target), "0.15.0")
            self.assertEqual(recover_pending_update(data_root), ())

    def test_failure_after_activation_restores_old_version_and_configuration(self):
        package = self.build_package(files={
            "version.txt": b"0.15.0\n",
            "programa.bin": b"programa nuevo",
            "nuevo.bin": b"archivo nuevo",
        })
        target, data_root = self.build_target()
        settings = data_root / "components" / "settings.ini"
        settings_bytes = settings.read_bytes()
        plan = plan_local_update(package, target, data_root=data_root)

        def fail_startup(_plan):
            raise RuntimeError("el arranque de prueba falló")

        with self.assertRaisesRegex(MediaError, "restauró la versión anterior"):
            activate_local_update(plan, verifier=fail_startup)
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa anterior")
        self.assertFalse((target / "nuevo.bin").exists())
        self.assertEqual((target / "solo-anterior.bin").read_bytes(), b"se conserva")
        self.assertEqual(settings.read_bytes(), settings_bytes)
        self.assertEqual(list((data_root / ".cache" / "updates").glob("pending-*.json")), [])
        self.assertEqual(list(target.glob(".mvs-update-*")), [])

        from threading import Event

        backups = data_root / ".cache" / "updates" / "backups"
        before_cancel = sorted(backups.glob("*"))
        cancel = Event()
        progress = []
        with self.assertRaises(Cancelled):
            activate_local_update(plan, cancel=cancel, progress=lambda value: (progress.append(value), cancel.set()))
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertTrue(any(value > 0 for value in progress))
        self.assertEqual(sorted(backups.glob("*")), before_cancel)

    def test_interrupted_marker_is_recovered_at_next_start(self):
        package = self.build_package(files={
            "version.txt": b"0.15.0\n",
            "programa.bin": b"programa nuevo",
            "nuevo.bin": b"archivo nuevo",
        })
        target, data_root = self.build_target()
        settings = data_root / "components" / "settings.ini"
        settings_bytes = settings.read_bytes()
        plan = plan_local_update(package, target, data_root=data_root)
        workspace = data_root / ".cache" / "updates"
        original_hash = local_updates._hash_file

        def crash_during_verification(path, size, expected, cancel, advance=None, label=None):
            path = Path(path)
            if (path.is_relative_to(target) and ".mvs-update-" not in path.parts
                    and any(workspace.glob("pending-*.json"))):
                raise SystemExit("corte simulado antes de confirmar")
            return original_hash(path, size, expected, cancel, advance, label)

        with patch("mi_video_studio.local_updates._hash_file", side_effect=crash_during_verification):
            with self.assertRaises(SystemExit):
                activate_local_update(plan)
        self.assertEqual(installed_version(target), "0.15.0")
        self.assertTrue(list(workspace.glob("pending-*.json")))
        self.assertEqual(recover_pending_update(data_root), ("0.14.0",))
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa anterior")
        self.assertFalse((target / "nuevo.bin").exists())
        self.assertEqual(settings.read_bytes(), settings_bytes)
        self.assertEqual(list(workspace.glob("pending-*.json")), [])

    def test_plan_requires_space_for_staging_and_backup_on_same_volume(self):
        package = self.build_package()
        target, data_root = self.build_target()
        plan = plan_local_update(package, target, data_root=data_root)
        self.assertEqual(plan.required_bytes, plan.total_bytes + plan.backup_bytes + plan.settings_bytes)
        self.assertGreater(plan.total_bytes, 0)
        self.assertGreater(plan.backup_bytes + plan.settings_bytes, 0)
        free = plan.required_bytes - 1
        self.assertGreater(free, plan.total_bytes)
        self.assertGreater(free, plan.backup_bytes + plan.settings_bytes)
        with patch("mi_video_studio.local_updates.shutil.disk_usage",
                   return_value=SimpleNamespace(free=free)):
            with self.assertRaisesRegex(MediaError, "No hay espacio suficiente") as error:
                plan_local_update(package, target, data_root=data_root)
            self.assertIn(str(free), str(error.exception))
        separate = iter([(101, plan.total_bytes), (202, plan.backup_bytes + plan.settings_bytes)])
        with patch("mi_video_studio.local_updates._disk_info", side_effect=lambda _path: next(separate)):
            checked = plan_local_update(package, target, data_root=data_root)
        self.assertEqual(checked.required_bytes, plan.required_bytes)
        self.assertEqual(checked.free_bytes, min(plan.total_bytes, plan.backup_bytes + plan.settings_bytes))
        self.assertLess(checked.free_bytes, checked.required_bytes)
        with patch("mi_video_studio.local_updates._disk_info",
                   side_effect=[(101, plan.total_bytes - 1), (202, plan.backup_bytes + plan.settings_bytes)]):
            with self.assertRaisesRegex(MediaError, "espacio suficiente"):
                plan_local_update(package, target, data_root=data_root)

    def test_portable_backup_excludes_data_folder_with_any_case(self):
        package = self.build_package()
        target, data_root = self.build_target("carpeta-datos", data_folder="Datos")
        private = data_root / "privado.bin"
        private.write_bytes(b"contenido personal")
        plan = plan_local_update(package, target, data_root=data_root)
        self.assertTrue(plan.backup_files)
        self.assertTrue(all(not relative.casefold().startswith("datos/") for relative in plan.backup_files))
        self.assertNotIn("privado.bin", " ".join(plan.backup_files))
        result = activate_local_update(plan)
        self.assertEqual(result.new_version, "0.15.0")
        self.assertEqual(installed_version(target), "0.15.0")
        self.assertEqual(private.read_bytes(), b"contenido personal")
        self.assertTrue((data_root / "components" / "settings.ini").is_file())

    def test_activation_rejects_target_changes_before_writing(self):
        package = self.build_package(files={
            "version.txt": b"0.15.0\n", "programa.bin": b"programa nuevo", "nuevo.bin": b"archivo nuevo"})
        changed_version, data_version = self.build_target("version-cambiada")
        plan = plan_local_update(package, changed_version, data_root=data_version)
        (changed_version / "version.txt").write_text("0.14.1\n", encoding="ascii")
        with self.assertRaisesRegex(MediaError, "versión instalada cambió"):
            activate_local_update(plan)
        self.assertEqual((changed_version / "programa.bin").read_bytes(), b"programa anterior")

        changed_mode, data_mode = self.build_target("modo-cambiado")
        plan = plan_local_update(package, changed_mode, data_root=data_mode)
        (changed_mode / "portable.flag").unlink()
        (changed_mode / "mvs-installed.flag").write_text("Mi Video Studio", encoding="ascii")
        with self.assertRaisesRegex(MediaError, "modo de instalación cambió"):
            activate_local_update(plan)
        self.assertEqual((changed_mode / "programa.bin").read_bytes(), b"programa anterior")

        appeared, data_appeared = self.build_target("nuevo-aparece")
        plan = plan_local_update(package, appeared, data_root=data_appeared)
        (appeared / "nuevo.bin").write_bytes(b"ajeno")
        with self.assertRaisesRegex(MediaError, "archivos de destino cambiaron"):
            activate_local_update(plan)
        self.assertEqual(installed_version(appeared), "0.14.0")
        self.assertEqual((appeared / "programa.bin").read_bytes(), b"programa anterior")
        self.assertEqual((appeared / "nuevo.bin").read_bytes(), b"ajeno")
        self.assertEqual(list(appeared.glob(".mvs-update-*")), [])
        self.assertEqual(list((data_appeared / ".cache" / "updates").glob("pending-*.json")), [])
        backups = data_appeared / ".cache" / "updates" / "backups"
        self.assertEqual(list(backups.glob("*")) if backups.exists() else [], [])

        removed, data_removed = self.build_target("archivo-eliminado")
        plan = plan_local_update(package, removed, data_root=data_removed)
        (removed / "programa.bin").unlink()
        with self.assertRaises(MediaError):
            activate_local_update(plan)
        self.assertEqual(installed_version(removed), "0.14.0")
        self.assertFalse((removed / "programa.bin").exists())
        self.assertEqual(list(removed.glob(".mvs-update-*")), [])
        self.assertEqual(list((data_removed / ".cache" / "updates").glob("pending-*.json")), [])

    def test_cancellation_before_marker_and_after_activation_restores_previous_version(self):
        package = self.build_package(files={
            "version.txt": b"0.15.0\n", "programa.bin": b"programa nuevo", "nuevo.bin": b"archivo nuevo"})
        target, data_root = self.build_target()
        settings = data_root / "components" / "settings.ini"
        settings_bytes = settings.read_bytes()
        plan = plan_local_update(package, target, data_root=data_root)
        workspace = data_root / ".cache" / "updates"

        cancel = Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            activate_local_update(plan, cancel=cancel)
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertFalse(workspace.exists())

        cancel = Event()

        def stop_before(value):
            if value >= 40:
                cancel.set()

        with self.assertRaises(Cancelled):
            activate_local_update(plan, cancel=cancel, progress=stop_before)
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa anterior")
        self.assertFalse((target / "nuevo.bin").exists())
        self.assertEqual(list(workspace.glob("pending-*.json")), [])
        backups = workspace / "backups"
        self.assertEqual(list(backups.glob("*")) if backups.exists() else [], [])
        self.assertEqual(list(target.glob(".mvs-update-*")), [])

        cancel = Event()

        def stop_after_first_file(value):
            if value > 70:
                cancel.set()

        with self.assertRaisesRegex(Cancelled, "restauró la versión anterior"):
            activate_local_update(plan, cancel=cancel, progress=stop_after_first_file)
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa anterior")
        self.assertFalse((target / "nuevo.bin").exists())
        self.assertEqual(settings.read_bytes(), settings_bytes)
        self.assertEqual(list(workspace.glob("pending-*.json")), [])
        self.assertEqual(list(target.glob(".mvs-update-*")), [])

        cancel = Event()
        progress = []

        def cancel_after_verify(_plan):
            cancel.set()

        with self.assertRaisesRegex(Cancelled, "restauró la versión anterior"):
            activate_local_update(plan, cancel=cancel, progress=progress.append, verifier=cancel_after_verify)
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa anterior")
        self.assertFalse((target / "nuevo.bin").exists())
        self.assertEqual(settings.read_bytes(), settings_bytes)
        self.assertNotIn(100, progress)
        self.assertEqual(list(workspace.glob("pending-*.json")), [])
        self.assertEqual(list(target.glob(".mvs-update-*")), [])

    def test_interrupted_update_blocks_new_activation_and_recovers_case_and_preferences(self):
        package = self.build_package("cambio-mayusculas", files={
            "version.txt": b"0.15.0\n", "Programa.bin": b"programa nuevo", "nuevo.bin": b"archivo nuevo"})
        target, data_root = self.build_target("mayusculas")
        settings = data_root / "components" / "settings.ini"
        settings_bytes = settings.read_bytes()
        plan = plan_local_update(package, target, data_root=data_root)
        self.assertIn("programa.bin", plan.backup_files)
        marker = self.interrupt_after_activation(plan, target, data_root)
        workspace = data_root / ".cache" / "updates"
        self.assertEqual(installed_version(target), "0.15.0")
        self.assertTrue(marker.is_file())
        self.assertEqual((target / "Programa.bin").read_bytes(), b"programa nuevo")
        self.assertEqual((target / "nuevo.bin").read_bytes(), b"archivo nuevo")

        next_package = self.build_package("siguiente", version="0.16.0", minimum="0.15.0")
        next_plan = plan_local_update(next_package, target, data_root=data_root)
        backups_before = sorted((workspace / "backups").iterdir())
        with self.assertRaisesRegex(MediaError, "pendiente de recuperación"):
            activate_local_update(next_plan)
        self.assertEqual(sorted((workspace / "backups").iterdir()), backups_before)
        self.assertEqual(list(workspace.glob("pending-*.json")), [marker])
        self.assertEqual(installed_version(target), "0.15.0")

        settings.write_text("[General]\nexport_encoder=h264_qsv\n", encoding="utf-8")
        self.assertEqual(recover_pending_update(data_root), ("0.14.0",))
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertEqual((target / "Programa.bin").read_bytes(), b"programa anterior")
        self.assertFalse((target / "nuevo.bin").exists())
        self.assertEqual(settings.read_bytes(), settings_bytes)
        self.assertEqual(list(workspace.glob("pending-*.json")), [])
        program_names = [path.name.casefold() for path in target.iterdir() if path.name.casefold() == "programa.bin"]
        self.assertEqual(program_names, ["programa.bin"])

    def test_recovery_rejects_corrupt_backup_and_modified_new_file_then_restores(self):
        package = self.build_package("corrupto", files={
            "version.txt": b"0.15.0\n", "programa.bin": b"programa nuevo"})
        target, data_root = self.build_target("respaldo-corrupto")
        settings = data_root / "components" / "settings.ini"
        settings_bytes = settings.read_bytes()
        plan = plan_local_update(package, target, data_root=data_root)
        marker = self.interrupt_after_activation(plan, target, data_root)
        backup = next((data_root / ".cache" / "updates" / "backups").iterdir())
        corrupt = backup / "anterior" / "programa.bin"
        original_backup = corrupt.read_bytes()
        corrupt.write_bytes(b"X" * len(original_backup))
        settings.write_text("[General]\nexport_encoder=h264_qsv\n", encoding="utf-8")
        changed_settings = settings.read_bytes()
        with self.assertRaisesRegex(MediaError, "restaurar|huella|recuperar"):
            recover_pending_update(data_root)
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa nuevo")
        self.assertEqual(installed_version(target), "0.15.0")
        self.assertEqual(settings.read_bytes(), changed_settings)
        self.assertFalse(any(".restaurar-" in path.name for path in target.iterdir()))
        self.assertTrue(marker.is_file())
        corrupt.write_bytes(original_backup)
        self.assertEqual(recover_pending_update(data_root), ("0.14.0",))
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa anterior")
        self.assertEqual(settings.read_bytes(), settings_bytes)
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertFalse(marker.exists())

        package = self.build_package("paquete-nuevo-modificado", files={
            "version.txt": b"0.15.0\n", "programa.bin": b"programa nuevo", "nuevo.bin": b"archivo nuevo"})
        target, data_root = self.build_target("destino-nuevo-modificado")
        plan = plan_local_update(package, target, data_root=data_root)
        marker = self.interrupt_after_activation(plan, target, data_root)
        (target / "nuevo.bin").write_bytes(b"editado por el usuario")
        with self.assertRaisesRegex(MediaError, "huella|recuperar"):
            recover_pending_update(data_root)
        self.assertEqual((target / "nuevo.bin").read_bytes(), b"editado por el usuario")
        self.assertEqual(installed_version(target), "0.15.0")
        self.assertTrue(marker.is_file())
        (target / "nuevo.bin").write_bytes(b"archivo nuevo")
        self.assertEqual(recover_pending_update(data_root), ("0.14.0",))
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertFalse((target / "nuevo.bin").exists())
        self.assertEqual((target / "programa.bin").read_bytes(), b"programa anterior")

    def test_recovery_rejects_corrupt_preferences_backup_then_restores_it(self):
        package = self.build_package("paquete-config-corrupta", files={
            "version.txt": b"0.15.0\n", "programa.bin": b"programa nuevo"})
        target, data_root = self.build_target("destino-config-corrupta")
        settings = data_root / "components" / "settings.ini"
        settings_bytes = settings.read_bytes()
        plan = plan_local_update(package, target, data_root=data_root)
        marker = self.interrupt_after_activation(plan, target, data_root)
        backup = next((data_root / ".cache" / "updates" / "backups").iterdir())
        config_backup = next((backup / "configuracion").iterdir())
        original_config = config_backup.read_bytes()
        config_backup.write_bytes("[General]\nexport_encoder=dañado\n".encode("utf-8"))
        settings.write_text("[General]\nexport_encoder=h264_qsv\n", encoding="utf-8")
        changed_settings = settings.read_bytes()
        with self.assertRaisesRegex(MediaError, "huella|restaurar|recuperar"):
            recover_pending_update(data_root)
        self.assertEqual(settings.read_bytes(), changed_settings)
        self.assertTrue(marker.is_file())
        self.assertFalse(any(".restaurar-" in path.name for path in settings.parent.iterdir()))
        config_backup.write_bytes(original_config)
        settings.unlink()
        self.assertEqual(recover_pending_update(data_root), ("0.14.0",))
        self.assertEqual(settings.read_bytes(), settings_bytes)
        self.assertEqual(installed_version(target), "0.14.0")
        self.assertFalse(marker.exists())

    def test_links_and_junctions_are_rejected_in_package_target_workspace_and_recovery(self):
        sentinel = self.root / "centinela"
        sentinel.mkdir()
        (sentinel / "dato.txt").write_text("intacto", encoding="utf-8")
        package = self.build_package()
        target, data_root = self.build_target("enlace-destino")
        link = target / "enlace"
        make_junction(link, sentinel)
        try:
            with self.assertRaisesRegex(MediaError, "enlaces o uniones"):
                plan_local_update(package, target, data_root=data_root)
        finally:
            remove_link(link)

        linked_package = self.build_package("paquete-enlace")
        link = linked_package / "enlace"
        make_junction(link, sentinel)
        try:
            with self.assertRaisesRegex(MediaError, "enlaces o uniones"):
                plan_local_update(linked_package, target, data_root=data_root)
        finally:
            remove_link(link)

        junction_target = self.root / "portable-enlace"
        junction_target.mkdir()
        (junction_target / "version.txt").write_text("0.14.0\n", encoding="ascii")
        (junction_target / "portable.flag").write_text("Mi Video Studio\n", encoding="ascii")
        data_link = junction_target / "datos"
        make_junction(data_link, sentinel)
        try:
            with self.assertRaisesRegex(MediaError, "datos del portable|enlaces o uniones"):
                plan_local_update(package, junction_target, data_root=data_link)
        finally:
            remove_link(data_link)

        target2, data_root2 = self.build_target("respaldo-enlace")
        plan2 = plan_local_update(package, target2, data_root=data_root2)
        workspace = data_root2 / ".cache" / "updates"
        workspace.mkdir(parents=True)
        backups_link = workspace / "backups"
        make_junction(backups_link, sentinel)
        try:
            with self.assertRaisesRegex(MediaError, "enlaces o uniones"):
                activate_local_update(plan2)
        finally:
            remove_link(backups_link)
        self.assertEqual(installed_version(target2), "0.14.0")
        self.assertEqual((sentinel / "dato.txt").read_text(encoding="utf-8"), "intacto")

        target3, data_root3 = self.build_target("recuperacion-enlace")
        plan3 = plan_local_update(package, target3, data_root=data_root3)
        marker = self.interrupt_after_activation(plan3, target3, data_root3)
        backup_dir = next((data_root3 / ".cache" / "updates" / "backups").iterdir())
        previous = backup_dir / "anterior"
        shutil.rmtree(previous)
        make_junction(previous, sentinel)
        try:
            with self.assertRaisesRegex(MediaError, "destino o el respaldo|enlaces o uniones"):
                recover_pending_update(data_root3)
            self.assertEqual((sentinel / "dato.txt").read_text(encoding="utf-8"), "intacto")
            self.assertTrue(marker.is_file())
        finally:
            remove_link(previous)

    def test_maintenance_cli_shows_plan_and_requires_confirmation_before_applying(self):
        from scripts import maintenance

        package = self.build_package()
        target, data_root = self.build_target()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(sys, "argv", ["maintenance.py", "planificar-actualizacion", str(package), str(target),
                                            "--datos", str(data_root)]):
                self.assertEqual(maintenance.main(), 0)
        text = output.getvalue()
        for expected in ("Versión anterior: 0.14.0", "versión nueva: 0.15.0", "Cambios:", "Mejoras de prueba",
                         "espacio requerido:", "Plan de recuperación:", "restaurarán automáticamente"):
            self.assertIn(expected, text)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(sys, "argv", ["maintenance.py", "aplicar-actualizacion", str(package), str(target),
                                            "--datos", str(data_root)]):
                self.assertEqual(maintenance.main(), 0)
        self.assertIn("--confirmar", output.getvalue())
        self.assertEqual(installed_version(target), "0.14.0")

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(sys, "argv", ["maintenance.py", "aplicar-actualizacion", str(package), str(target),
                                            "--datos", str(data_root), "--confirmar"]):
                self.assertEqual(maintenance.main(), 0)
        self.assertIn("Actualizado de 0.14.0 a 0.15.0", output.getvalue())
        self.assertEqual(installed_version(target), "0.15.0")


if __name__ == "__main__":
    unittest.main()
