import importlib.util
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


BOOTSTRAP_FILE = Path(__file__).resolve().parents[1] / "bootstrap.py"
SPEC = importlib.util.spec_from_file_location("one_click_host_bootstrap", BOOTSTRAP_FILE)
BOOTSTRAP = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = BOOTSTRAP
SPEC.loader.exec_module(BOOTSTRAP)


class BootstrapRecoveryTests(unittest.TestCase):
    def test_normal_and_debug_launch_target_only_main_py(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_file = root / "main.py"
            app_file.write_text("# test\n", encoding="ascii")
            python = root / ".venv" / "Scripts" / "python.exe"
            pythonw = python.with_name("pythonw.exe")
            python.parent.mkdir(parents=True)
            python.write_text("python", encoding="ascii")
            pythonw.write_text("pythonw", encoding="ascii")
            with mock.patch.object(BOOTSTRAP, "ROOT", root), \
                 mock.patch.object(BOOTSTRAP, "APP_FILE", app_file), \
                 mock.patch.object(BOOTSTRAP.subprocess, "Popen") as popen:
                BOOTSTRAP.launch(python)
                BOOTSTRAP.launch(python, debug=True)
            self.assertEqual(popen.call_count, 2)
            self.assertEqual(popen.call_args_list[0].args[0], [str(pythonw), str(app_file)])
            self.assertEqual(popen.call_args_list[1].args[0], [str(python), str(app_file)])
            self.assertTrue(all(call.kwargs["cwd"] == root for call in popen.call_args_list))

    def test_incomplete_modular_project_is_rejected_before_python_setup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "requirements.txt").write_text("x\n", encoding="ascii")
            (root / "main.py").write_text("# test\n", encoding="ascii")
            with mock.patch.object(BOOTSTRAP, "ROOT", root), \
                 mock.patch.object(BOOTSTRAP, "VENV_DIR", root / ".venv"), \
                 mock.patch.object(BOOTSTRAP, "REQUIREMENTS", root / "requirements.txt"), \
                 mock.patch.object(BOOTSTRAP, "APP_FILE", root / "main.py"), \
                 mock.patch.object(BOOTSTRAP, "_pip_available") as pip_available:
                with self.assertRaisesRegex(BOOTSTRAP.BootstrapError, "oneclickhost"):
                    BOOTSTRAP.prepare_environment()
            pip_available.assert_not_called()

    def test_valid_environment_with_unchanged_requirements_skips_pip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            venv_dir = root / ".venv"
            python = venv_dir / "Scripts" / "python.exe"
            python.parent.mkdir(parents=True)
            python.write_text("valid sentinel", encoding="ascii")
            requirements = root / "requirements.txt"
            requirements.write_text("waitress>=3.0\n", encoding="ascii")
            (root / "main.py").write_text("# test\n", encoding="ascii")
            (root / "oneclickhost").mkdir()
            (root / "oneclickhost" / "__init__.py").write_text("", encoding="ascii")
            fingerprint = venv_dir / ".1clickhost-requirements.sha256"
            fingerprint.write_text(BOOTSTRAP.requirements_digest(requirements), encoding="ascii")
            with mock.patch.object(BOOTSTRAP, "ROOT", root), \
                 mock.patch.object(BOOTSTRAP, "VENV_DIR", venv_dir), \
                 mock.patch.object(BOOTSTRAP, "REQUIREMENTS", requirements), \
                 mock.patch.object(BOOTSTRAP, "APP_FILE", root / "main.py"), \
                 mock.patch.object(BOOTSTRAP, "FINGERPRINT", fingerprint), \
                 mock.patch.object(BOOTSTRAP, "_version_ok", return_value=True), \
                 mock.patch.object(BOOTSTRAP, "_pip_available", return_value=True), \
                 mock.patch.object(BOOTSTRAP, "_dependencies_valid", return_value=True), \
                 mock.patch.object(BOOTSTRAP, "run") as run:
                selected = BOOTSTRAP.prepare_environment()
            self.assertEqual(selected, python)
            run.assert_not_called()

    def test_backup_names_are_unique_and_keep_the_broken_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            venv_dir = Path(temporary) / ".venv"
            venv_dir.mkdir()
            stamp = datetime(2026, 11, 30, 10, 20, 30)
            first = BOOTSTRAP.candidate_backup_path(venv_dir, stamp)
            self.assertEqual(first.name, ".venv.broken-20261130-102030")
            first.mkdir()
            second = BOOTSTRAP.candidate_backup_path(venv_dir, stamp)
            self.assertEqual(second.name, ".venv.broken-20261130-102030-1")

    def test_damaged_venv_is_renamed_before_recreation_in_an_isolated_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            venv_dir = root / ".venv"
            broken_python = venv_dir / "Scripts" / "python.exe"
            broken_python.parent.mkdir(parents=True)
            broken_python.write_text("broken sentinel", encoding="ascii")
            requirements = root / "requirements.txt"
            requirements.write_text("customtkinter>=5.2.2\n", encoding="ascii")
            app_file = root / "main.py"
            app_file.write_text("# isolated bootstrap test\n", encoding="ascii")
            (root / "oneclickhost").mkdir()
            (root / "oneclickhost" / "__init__.py").write_text("", encoding="ascii")

            def create_environment(target):
                python = target / "Scripts" / "python.exe"
                python.parent.mkdir(parents=True, exist_ok=True)
                python.write_text("replacement sentinel", encoding="ascii")

            version_results = iter((False, True))
            pip_results = iter((True, True))
            fake_builder = SimpleNamespace(create=create_environment)
            with mock.patch.object(BOOTSTRAP, "ROOT", root), \
                 mock.patch.object(BOOTSTRAP, "VENV_DIR", venv_dir), \
                 mock.patch.object(BOOTSTRAP, "REQUIREMENTS", requirements), \
                 mock.patch.object(BOOTSTRAP, "APP_FILE", app_file), \
                 mock.patch.object(BOOTSTRAP, "FINGERPRINT", venv_dir / ".1clickhost-requirements.sha256"), \
                 mock.patch.object(BOOTSTRAP, "_version_ok", side_effect=lambda _path: next(version_results)), \
                 mock.patch.object(BOOTSTRAP, "_pip_available", side_effect=lambda _path: next(pip_results)), \
                 mock.patch.object(BOOTSTRAP, "_dependencies_valid", return_value=True), \
                 mock.patch.object(BOOTSTRAP.venv, "EnvBuilder", return_value=fake_builder), \
                 mock.patch.object(BOOTSTRAP, "run", return_value=subprocess.CompletedProcess([], 0)):
                selected = BOOTSTRAP.prepare_environment()

            self.assertEqual(selected, venv_dir / "Scripts" / "python.exe")
            backups = list(root.glob(".venv.broken-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(
                (backups[0] / "Scripts" / "python.exe").read_text(encoding="ascii"),
                "broken sentinel",
            )
            self.assertEqual(selected.read_text(encoding="ascii"), "replacement sentinel")
            self.assertTrue((venv_dir / ".1clickhost-requirements.sha256").is_file())

    def test_unusable_base_python_does_not_rename_the_existing_venv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            venv_dir = root / ".venv"
            venv_dir.mkdir()
            sentinel = venv_dir / "keep.txt"
            sentinel.write_text("preserve", encoding="ascii")
            (root / "requirements.txt").write_text("x\n", encoding="ascii")
            (root / "main.py").write_text("# test\n", encoding="ascii")
            (root / "oneclickhost").mkdir()
            (root / "oneclickhost" / "__init__.py").write_text("", encoding="ascii")
            with mock.patch.object(BOOTSTRAP, "ROOT", root), \
                 mock.patch.object(BOOTSTRAP, "VENV_DIR", venv_dir), \
                 mock.patch.object(BOOTSTRAP, "REQUIREMENTS", root / "requirements.txt"), \
                 mock.patch.object(BOOTSTRAP, "APP_FILE", root / "main.py"), \
                 mock.patch.object(BOOTSTRAP, "FINGERPRINT", venv_dir / ".fingerprint"), \
                 mock.patch.object(BOOTSTRAP, "_pip_available", return_value=False):
                with self.assertRaises(BOOTSTRAP.BootstrapError):
                    BOOTSTRAP.prepare_environment()
            self.assertEqual(sentinel.read_text(encoding="ascii"), "preserve")
            self.assertEqual(list(root.glob(".venv.broken-*")), [])

    def test_failed_recreation_keeps_the_damaged_environment_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            venv_dir = root / ".venv"
            venv_dir.mkdir()
            sentinel = venv_dir / "damaged.txt"
            sentinel.write_text("keep", encoding="ascii")
            requirements = root / "requirements.txt"
            requirements.write_text("x\n", encoding="ascii")
            app_file = root / "main.py"
            app_file.write_text("# test\n", encoding="ascii")
            (root / "oneclickhost").mkdir()
            (root / "oneclickhost" / "__init__.py").write_text("", encoding="ascii")
            with mock.patch.object(BOOTSTRAP, "ROOT", root), \
                 mock.patch.object(BOOTSTRAP, "VENV_DIR", venv_dir), \
                 mock.patch.object(BOOTSTRAP, "REQUIREMENTS", requirements), \
                 mock.patch.object(BOOTSTRAP, "APP_FILE", app_file), \
                 mock.patch.object(BOOTSTRAP, "FINGERPRINT", venv_dir / ".fingerprint"), \
                 mock.patch.object(BOOTSTRAP, "_version_ok", return_value=False), \
                 mock.patch.object(BOOTSTRAP, "_pip_available", return_value=True), \
                 mock.patch.object(BOOTSTRAP.venv, "EnvBuilder", side_effect=OSError("test failure")):
                with self.assertRaisesRegex(BOOTSTRAP.BootstrapError, "Could not create the local .venv"):
                    BOOTSTRAP.prepare_environment()
            backups = list(root.glob(".venv.broken-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual((backups[0] / "damaged.txt").read_text(encoding="ascii"), "keep")

    def test_bootstrap_os_lock_is_scoped_and_released_after_exception(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with mock.patch.object(BOOTSTRAP, "ROOT", root):
                with self.assertRaisesRegex(RuntimeError, "test exit"):
                    with BOOTSTRAP.bootstrap_lock(timeout=0.1):
                        self.assertTrue((root / ".1clickhost-bootstrap.lock").is_file())
                        raise RuntimeError("test exit")
                with BOOTSTRAP.bootstrap_lock(timeout=0.1):
                    self.assertTrue((root / ".1clickhost-bootstrap.lock").is_file())


if __name__ == "__main__":
    unittest.main()
