from __future__ import annotations

from pathlib import Path

import start


def test_ensure_venv_recreates_directory_without_python(tmp_path: Path, monkeypatch) -> None:
    venv_dir = tmp_path / ".venv"
    venv_dir.mkdir()
    monkeypatch.setattr(start, "VENV_DIR", venv_dir)
    calls: list[tuple[str, bool, bool]] = []

    def create(path: str, *, clear: bool, with_pip: bool) -> None:
        calls.append((path, clear, with_pip))
        python = start._python()
        python.parent.mkdir(parents=True)
        python.touch()

    monkeypatch.setattr(start.venv, "create", create)

    start.ensure_venv()

    assert calls == [(str(venv_dir), True, True)]
    assert start._python().is_file()


def test_install_deps_uses_venv_python_for_pip(tmp_path: Path, monkeypatch) -> None:
    venv_dir = tmp_path / ".venv"
    requirements = tmp_path / "requirements.txt"
    root = tmp_path
    monkeypatch.setattr(start, "VENV_DIR", venv_dir)
    monkeypatch.setattr(start, "REQUIREMENTS", requirements)
    monkeypatch.setattr(start, "ROOT", root)
    calls: list[tuple[list[str], str, int]] = []

    def check_call(command: list[str], *, cwd: str, stdout: int) -> None:
        calls.append((command, cwd, stdout))

    monkeypatch.setattr(start.subprocess, "check_call", check_call)

    start.install_deps()

    assert calls == [
        (
            [
                str(start._python()),
                "-m",
                "pip",
                "install",
                "-q",
                "-r",
                str(requirements),
            ],
            str(root),
            start.subprocess.DEVNULL,
        )
    ]
