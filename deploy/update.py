"""Daily update: take the tested `release` branch, try it, go back if the logger is not healthy."""
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("HP_ROOT", "/opt/heatpump"))
SYSTEM = Path("/")
REPO = os.environ.get("HP_REPO", "dmymat/heat-pump")
API, CODE = "https://api.github.com", "https://codeload.github.com"
HEALTH, WAIT_S = "http://127.0.0.1:8080/health", 600
log = logging.getLogger("update")


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "heat-pump-updater"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def systemctl(*args):
    return subprocess.run(["systemctl", *args]).returncode == 0


def restart():
    systemctl("daemon-reload")
    systemctl("restart", "heatpump.service", "heatpump-net.service")


def system_files(release):
    """Copy changed files of deploy/rootfs into the system. Returns what is needed to put the old ones back."""
    src, undo = release / "deploy/rootfs", {}
    for f in sorted(p for p in src.rglob("*") if p.is_file()) if src.exists() else ():
        dest = SYSTEM / f.relative_to(src)
        old = dest.read_bytes() if dest.exists() else None
        if old != f.read_bytes():
            undo[dest] = old
            put(dest, f.read_bytes())
    if undo:
        log.info("system files changed: %s", ", ".join(d.name for d in undo))
        subprocess.run(["systemd-sysusers", "heatpump.conf"])
        systemctl("daemon-reload")
        systemctl("enable", *(release / "deploy/units").read_text().split())
    return undo


def put(dest, data):
    if data is None:
        dest.unlink(missing_ok=True)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".heatpump-new")
    tmp.write_bytes(data)
    tmp.chmod(0o644)
    tmp.replace(dest)


def healthy(version):
    end = time.monotonic() + WAIT_S
    while time.monotonic() < end:
        time.sleep(10)
        try:
            state = json.loads(get(HEALTH))
            if state["ok"] and state["version"] == version and systemctl("is-active", "--quiet", "heatpump-net.service"):
                return True
        except (OSError, ValueError):
            pass
    return False


def point(name, target):
    tmp = ROOT / f"{name}.new"
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(target)
    tmp.replace(ROOT / name)


def install(sha, tar_bytes):
    """Unpack one release next to the running one and check that it starts at all."""
    sys.path.insert(0, str(Path(__file__).parent))
    dest = ROOT / "releases" / sha
    tmp = ROOT / "releases" / "unpacking"
    shutil.rmtree(tmp, ignore_errors=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as t:
        t.extractall(tmp, filter="data")
    top, = tmp.iterdir()
    from libs import ensure
    lib = ensure(top / "deploy/wheels.lock", ROOT / "lib")
    (top / "release.env").write_text(f"PYTHONPATH={lib}\nHP_VERSION={sha[:7]}\n")
    subprocess.run([sys.executable, "-m", "heatpump.main", "--check"], cwd=top, check=True, timeout=300,
                   env={**os.environ, "PYTHONPATH": str(lib)})
    shutil.rmtree(dest, ignore_errors=True)
    top.rename(dest)
    shutil.rmtree(tmp)
    return dest


def cleanup(keep):
    for d in (ROOT / "releases").iterdir():
        if d.name not in keep:
            shutil.rmtree(d, ignore_errors=True)
    used = {(ROOT / "releases" / k / "release.env").read_text().split("=")[1].split("\n")[0] for k in keep
            if (ROOT / "releases" / k / "release.env").exists()}
    for d in (ROOT / "lib").iterdir():
        if str(d) not in used:
            shutil.rmtree(d, ignore_errors=True)


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    old = (ROOT / "current").resolve().name
    sha = json.loads(get(f"{API}/repos/{REPO}/commits/release"))["sha"]
    bad = ROOT / "failed"           # a version that did not work here is not tried again
    if sha == old or bad.exists() and bad.read_text().strip() == sha:
        log.info("nothing new")
        return
    try:
        dest = install(sha, get(f"{CODE}/{REPO}/tar.gz/{sha}"))
    except (subprocess.SubprocessError, ValueError) as e:
        bad.write_text(sha)
        sys.exit(f"{sha[:7]} rejected: {e}")
    undo = system_files(dest)
    point("current", dest.relative_to(ROOT))
    restart()
    if healthy(sha[:7]):
        log.info("updated %s -> %s", old[:7], sha[:7])
        cleanup({old, sha})
        return
    bad.write_text(sha)
    for path, data in undo.items():
        put(path, data)
    point("current", Path("releases") / old)
    restart()
    sys.exit(f"{sha[:7]} was not healthy, went back to {old[:7]}")


if __name__ == "__main__":
    main()
