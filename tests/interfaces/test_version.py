"""Verify release metadata and build identity without requiring a Git checkout."""

# pylint: disable=missing-function-docstring

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import patch

from flights_skill import __version__, version
from flights_skill.version import _build_version, _revision, _source_id


class BuildIdentityTests(unittest.TestCase):
    """Distinguish source changes even when the repository revision is unavailable."""

    def setUp(self):
        # TestCase.enterContext registers cleanup even when a test fails.
        # pylint: disable-next=consider-using-with
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_release_matches_project_and_locked_package_when_present(self):
        root = Path(__file__).resolve().parents[2]
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        project, lock = root / "pyproject.toml", root / "uv.lock"
        if project.is_file():
            metadata = tomllib.loads(project.read_text(encoding="utf-8"))["project"]
            self.assertEqual((metadata["name"], metadata["version"]), (version.NAME, __version__))
        if lock.is_file():
            packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
            releases = [p["version"] for p in packages if p["name"] == version.NAME]
            self.assertEqual(releases, [__version__])

    def test_fingerprint_tracks_source_names_and_bytes_but_ignores_generated_files(self):
        source = self.root / "flights_skill/search/routes.py"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"value = 1")
        original = _source_id(self.root)
        self.assertRegex(original, r"^[a-f0-9]{12}$")
        for name in ("flights_skill/__pycache__/routes.pyc", "mcp_server.log", "tests/test_x.py"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"ignored")
        self.assertEqual(_source_id(self.root), original)
        source.write_bytes(b"value = 2")
        edited = _source_id(self.root)
        self.assertNotEqual(edited, original)
        source.rename(source.with_name("offers.py"))
        self.assertNotEqual(_source_id(self.root), edited)

    def test_runtime_inputs_affect_the_fingerprint(self):
        (self.root / "flights_skill").mkdir()
        (self.root / "flights_skill/__init__.py").touch()
        (self.root / "flights_skill/ui").mkdir()
        for name in ("pyproject.toml", "uv.lock", ".python-version", "launch-mcp.sh",
                     "flights_skill/ui/carousel.html", "flights_skill/ui/carousel.js",
                     "flights_skill/ui/carousel.css", "flights_skill/ui/bridge.js"):
            with self.subTest(name=name):
                path = self.root / name
                path.write_bytes(b"before")
                before = _source_id(self.root)
                path.write_bytes(b"after")
                self.assertNotEqual(_source_id(self.root), before)

    def test_missing_or_unreadable_sources_do_not_imply_a_restart(self):
        self.assertIsNone(_source_id(self.root))
        with patch.object(Path, "read_bytes", side_effect=PermissionError):
            self.assertIsNone(version.get_version()["restart_required"])

    def test_edit_during_git_lookup_requires_restart(self):
        package = self.root / "flights_skill"
        package.mkdir()
        (self.root / ".git").mkdir()
        module = package / "version.py"
        module.write_bytes(Path(version.__file__).read_bytes())
        initial = _source_id(self.root)

        def git_status(*_args, **_kwargs):
            (package / "server.py").write_bytes(b"# files changed during startup\n")
            return subprocess.CompletedProcess([], 0, stdout=b"")

        spec = spec_from_file_location("flights_skill._test_startup", module)
        snapshot = module_from_spec(spec)
        with patch.object(subprocess, "run", side_effect=git_status):
            spec.loader.exec_module(snapshot)
        running = snapshot.get_version()
        self.assertEqual(running["source_id"], initial)
        self.assertTrue(running["restart_required"])

    @patch("flights_skill.version.subprocess.run")
    def test_git_status_distinguishes_clean_staged_unstaged_and_new_files(self, run):
        (self.root / ".git").touch()  # Worktrees use a file instead of a directory.
        for width in (40, 64):
            header = b"# branch.oid " + b"a" * width + b"\n# branch.head (detached)\n"
            for status in (b"", b"1 M. N... file", b"1 .M N... file", b"? new.py"):
                with self.subTest(width=width, status=status):
                    run.return_value.stdout = header + status
                    self.assertEqual(_revision(self.root), ("a" * 12, bool(status)))

    @patch("flights_skill.version.subprocess.run")
    def test_no_checkout_invalid_revision_or_unavailable_git(self, run):
        self.assertEqual(_revision(self.root), (None, None))
        run.assert_not_called()
        (self.root / ".git").mkdir()
        for oid in (b"(initial)", b"a" * 39, b"z" * 40, b"a" * 40 + b" extra"):
            run.return_value.stdout = b"# branch.oid " + oid
            self.assertEqual(_revision(self.root), (None, None))
        for error in (FileNotFoundError(), subprocess.CalledProcessError(1, "git"),
                      subprocess.TimeoutExpired("git", 2)):
            with self.subTest(error=type(error).__name__):
                run.side_effect = error
                self.assertEqual(_revision(self.root), (None, None))

    def test_version_falls_back_to_source_then_release(self):
        self.assertEqual(_build_version("abc", True, "def"), f"{__version__}+gabc.dirty.sdef")
        self.assertEqual(_build_version("abc", False, "def"), f"{__version__}+gabc.sdef")
        self.assertEqual(_build_version(None, None, "def"), f"{__version__}+sdef")
        self.assertEqual(_build_version(None, None, None), __version__)
