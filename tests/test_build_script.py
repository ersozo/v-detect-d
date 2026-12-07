"""scripts/build.py: finding Inno Setup's ISCC.exe."""

import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("build_script", os.path.join(ROOT, "scripts", "build.py"))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def _iscc(folder):
    folder.mkdir(parents=True)
    exe = folder / "ISCC.exe"
    exe.write_bytes(b"")
    return str(exe)


def test_per_user_install_found(tmp_path, monkeypatch):
    monkeypatch.setattr(build.shutil, "which", lambda name: None)
    exe = _iscc(tmp_path / "Local" / "Programs" / "Inno Setup 6")
    assert build.find_iscc({"LOCALAPPDATA": str(tmp_path / "Local")}) == exe


def test_explicit_env_wins_and_accepts_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(build.shutil, "which", lambda name: None)
    _iscc(tmp_path / "Local" / "Programs" / "Inno Setup 6")
    custom = _iscc(tmp_path / "Araçlar" / "Inno")
    env = {"LOCALAPPDATA": str(tmp_path / "Local"), "ISCC": os.path.dirname(custom)}
    assert build.find_iscc(env) == custom


def test_newest_version_folder_first(tmp_path, monkeypatch):
    monkeypatch.setattr(build.shutil, "which", lambda name: None)
    _iscc(tmp_path / "PF" / "Inno Setup 5")
    new = _iscc(tmp_path / "PF" / "Inno Setup 6")
    assert build.find_iscc({"ProgramFiles": str(tmp_path / "PF")}) == new


def test_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr(build.shutil, "which", lambda name: None)
    monkeypatch.setattr(build.os.path, "isfile", lambda p: False)
    assert build.find_iscc({}) is None


class _Proc:
    def __init__(self, code, out):
        self.returncode, self.stdout = code, out


def _runner(results):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return results[len(calls) - 1]
    return run, calls


AV_ERR = "Error: Resource update error: EndUpdateResource failed, try excluding the Output folder (110)"


def test_iscc_retries_antivirus_lock(capsys):
    run, calls = _runner([_Proc(2, AV_ERR), _Proc(2, AV_ERR), _Proc(0, "Successful compile")])
    assert build.run_iscc(["iscc"], run=run, sleep=lambda s: None)
    assert len(calls) == 3 and "retrying" in capsys.readouterr().out


def test_iscc_gives_up_after_attempts(capsys):
    run, calls = _runner([_Proc(2, AV_ERR)] * 4)
    assert not build.run_iscc(["iscc"], run=run, sleep=lambda s: None)
    assert len(calls) == 4 and "exclude this project's Output folder" in capsys.readouterr().out


def test_iscc_other_errors_not_retried():
    run, calls = _runner([_Proc(2, "Error on line 33: Source file not found")])
    assert not build.run_iscc(["iscc"], run=run, sleep=lambda s: None)
    assert len(calls) == 1
