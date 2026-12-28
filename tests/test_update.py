import hashlib
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "deploy"))
import libs  # noqa: E402
import update  # noqa: E402


def release(main_py, lock, unit="new"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, text in {"heatpump/__init__.py": "", "heatpump/main.py": main_py, "deploy/wheels.lock": lock,
                           "deploy/units": "x.service", "deploy/rootfs/etc/x.service": unit, "deploy/rootfs/etc/y.conf": "y"}.items():
            info = tarfile.TarInfo("heat-pump-x/" + name)
            info.size = len(text)
            t.addfile(info, io.BytesIO(text.encode()))
    return buf.getvalue()


@pytest.fixture
def box(tmp_path, monkeypatch):
    wheel = tmp_path / "w.whl"
    with zipfile.ZipFile(wheel, "w") as z:
        z.writestr("somelib.py", "x = 1")
    lock = f"# files\n{wheel.as_uri()} {hashlib.sha256(wheel.read_bytes()).hexdigest()}\n"
    old = "a" * 40
    root = tmp_path / "opt"
    (root / "releases" / old).mkdir(parents=True)
    lib = libs.ensure(_file(tmp_path / "old.lock", lock), root / "lib")
    (root / "releases" / old / "release.env").write_text(f"PYTHONPATH={lib}\nHP_VERSION=aaaaaaa\n")
    (root / "current").symlink_to(f"releases/{old}")
    state = {"sha": "b" * 40, "code": "import somelib", "lock": lock, "restarts": 0, "healthy": True}
    monkeypatch.setattr(update, "ROOT", root)
    monkeypatch.setattr(update, "SYSTEM", tmp_path / "sys")
    _file(tmp_path / "sys/etc/x.service", "old")
    monkeypatch.setattr(update, "systemctl", lambda *a: True)
    monkeypatch.setattr(update.subprocess, "run", lambda cmd, _run=update.subprocess.run, **kw:
                        None if cmd[0] == "systemd-sysusers" else _run(cmd, **kw))
    state_files = lambda: {p.name: p.read_text() for p in (tmp_path / "sys/etc").iterdir()}  # noqa: E731
    monkeypatch.setattr(update, "get", lambda url: json.dumps({"sha": state["sha"]}).encode() if "/commits/" in url
                        else release(state["code"], state["lock"]))
    monkeypatch.setattr(update, "restart", lambda: state.update(restarts=state["restarts"] + 1))
    monkeypatch.setattr(update, "healthy", lambda version: state["healthy"])
    state["files"] = state_files
    state["now"] = lambda: (root / "current").resolve().name[0]
    return state


def _file(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_good_version_is_installed_once(box):
    update.main()
    assert box["now"]() == "b" and box["restarts"] == 1
    assert box["files"]() == {"x.service": "new", "y.conf": "y"}
    update.main()
    assert box["restarts"] == 1


def test_unhealthy_version_is_rolled_back_and_not_retried(box):
    box["healthy"] = False
    with pytest.raises(SystemExit):
        update.main()
    assert box["now"]() == "a" and box["restarts"] == 2
    assert box["files"]() == {"x.service": "old"}               # system files are put back too
    update.main()
    assert box["restarts"] == 2
    box.update(sha="c" * 40, healthy=True)          # a fixed version is taken again
    update.main()
    assert box["now"]() == "c"


def test_broken_code_or_library_never_replaces_the_running_version(box):
    box["code"] = "import missing_module"
    with pytest.raises(SystemExit):
        update.main()
    assert box["now"]() == "a" and box["restarts"] == 0
    box.update(sha="d" * 40, code="", lock=box["lock"][:-5] + "0000\n")       # wrong checksum
    with pytest.raises(SystemExit):
        update.main()
    assert box["now"]() == "a" and box["restarts"] == 0
