"""Makes the microSD card for the Raspberry Pi Zero W. Run on the PC:  python3 tools/make_sd.py

Erases the chosen card. Wi-Fi is not asked here: the Raspberry opens its own network "HeatPump"
and asks there. Keys and passwords are made once and kept in secrets/ (never committed).
"""
import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "deploy")]
from libs import ensure  # noqa: E402

REPO, PAGE = "dmymat/heat-pump", "https://dmymat.github.io/heat-pump/"
IMAGES = "https://downloads.raspberrypi.com/raspios_lite_armhf/images/"
SECRETS = ROOT / "secrets"
CACHE = Path.home() / ".cache/heatpump"


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, text=True, **kw)


def out(*cmd):
    return run(*cmd, stdout=subprocess.PIPE).stdout.strip()


# -- keys -------------------------------------------------------------------------
def settings():
    f = SECRETS / "settings.json"
    s = json.loads(f.read_text()) if f.exists() else {}
    for key, new in {"country": lambda: "PL", "tz": lambda: "Europe/Warsaw",
                     "data_key": lambda: base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="),
                     "mcp_token": lambda: secrets.token_hex(18), "panel_password": lambda: secrets.token_hex(4),
                     "ap_password": lambda: f"{secrets.randbelow(10**8):08}"}.items():
        if key not in s:
            s[key] = new()
    SECRETS.mkdir(mode=0o700, exist_ok=True)
    f.touch(0o600)
    f.write_text(json.dumps(s, indent=1, ensure_ascii=False))
    return s


def keys(offline):
    """deploy_key lets the Raspberry push to this one repository; admin_key is for your ssh login."""
    for name in ("deploy_key", "admin_key"):
        if not (SECRETS / name).exists():
            run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"heatpump {name}", "-f", SECRETS / name)
    hosts = SECRETS / "known_hosts"
    if offline:
        hosts.write_text("")
        return
    hosts.write_text("".join(f"github.com {k}\n" for k in json.loads(out("gh", "api", "meta"))["ssh_keys"]))
    pub = (SECRETS / "deploy_key.pub").read_text().split()[1]
    if pub not in out("gh", "api", f"repos/{REPO}/keys", "--jq", ".[].key"):
        run("gh", "repo", "deploy-key", "add", SECRETS / "deploy_key.pub", "-R", REPO, "-t", "raspberry", "--allow-write")


# -- image and card --------------------------------------------------------------
def image():
    CACHE.mkdir(parents=True, exist_ok=True)

    def page(url):
        with urllib.request.urlopen(url, timeout=60) as r:
            return r.read().decode()
    folder = sorted(set(re.findall(r"raspios_lite_armhf-[\d-]+/", page(IMAGES))))[-1]
    name = re.findall(r'[^">]+\.img\.xz', page(IMAGES + folder))[0]
    xz, img = CACHE / name, CACHE / name.removesuffix(".xz")
    if not img.exists():
        digest = page(f"{IMAGES}{folder}{name}.sha256").split()[0]
        print(f"Завантажую {name}")
        run("curl", "-fL", "--progress-bar", "-o", xz, f"{IMAGES}{folder}{name}")
        with open(xz, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                xz.unlink()
                sys.exit("Контрольна сума образу не збігається.")
        run("xz", "-d", "-T0", xz)
    return img


def cards():
    disks = json.loads(out("lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,TRAN,RM,HOTPLUG,MODEL,MOUNTPOINTS"))["blockdevices"]
    good = []
    for d in disks:
        mounts = [m for p in [d, *d.get("children", [])] for m in p.get("mountpoints") or [] if m]
        system = any(not m.startswith(("/media/", "/run/media/", "/mnt/")) for m in mounts)
        if (d["type"] == "disk" and (d["rm"] or d["hotplug"]) and (d["tran"] in ("usb", "mmc") or "mmcblk" in d["name"])
                and 4e9 < d["size"] < 260e9 and not system):
            good.append(d)
    return good


def choose_card(answer):
    found = cards()
    if not found:
        sys.exit("Картку не знайдено. Встав microSD і запусти ще раз.")
    for d in found:
        print(f"  {d['path']}  {d['size'] / 1e9:.0f} ГБ  {d['model'] or ''}")
    answer = answer or input("Усе на картці буде стерто. Введи її шлях повністю, щоб підтвердити: ").strip()
    match = [d for d in found if d["path"] == answer]
    if not match:
        sys.exit("Скасовано.")
    for p in match[0].get("children", []):
        if any(p.get("mountpoints") or []):
            run("sudo", "umount", p["path"])
    return answer


def write(img, dev):
    print("Записую й перевіряю, кілька хвилин")
    run("sudo", "dd", f"if={img}", f"of={dev}", "bs=4M", "conv=fsync", "status=progress")
    run("sudo", "blockdev", "--flushbufs", dev)
    size = img.stat().st_size
    if subprocess.run(["sudo", "cmp", "-n", str(size), str(img), dev]).returncode:
        sys.exit("Картка читається не так, як записана: вона несправна. Візьми іншу.")
    run("sudo", "partprobe", dev)
    run("sudo", "udevadm", "settle")


# -- our files -----------------------------------------------------------------------
def staging(tmp, s):
    """Everything we add, laid out like the card."""
    root, boot = tmp / "root", tmp / "boot"
    boot.mkdir(parents=True)
    shutil.copytree(ROOT / "deploy/rootfs", root)
    sha = out("git", "-C", ROOT, "rev-parse", "HEAD")
    if out("git", "-C", ROOT, "status", "--porcelain"):
        print("Увага: незбережені в git зміни на картку не потраплять.")
    rel = root / "opt/heatpump/releases" / sha
    rel.mkdir(parents=True)
    archive = subprocess.Popen(["git", "-C", str(ROOT), "archive", "HEAD"], stdout=subprocess.PIPE)
    run("tar", "-x", "-C", rel, stdin=archive.stdout)
    lib = ensure(rel / "deploy/wheels.lock", CACHE / "lib")
    shutil.copytree(lib, root / "opt/heatpump/lib" / lib.name)
    (rel / "release.env").write_text(f"PYTHONPATH=/opt/heatpump/lib/{lib.name}\nHP_VERSION={sha[:7]}\n")
    (root / "opt/heatpump/current").symlink_to(f"releases/{sha}")

    state = root / "var/lib/heatpump"
    state.mkdir(parents=True)
    for name in ("deploy_key", "known_hosts"):
        shutil.copy(SECRETS / name, state / name)
    conf = {"data_key": s["data_key"], "mcp_token": s["mcp_token"], "panel_password": s["panel_password"],
            "ap_password": s["ap_password"], "tz": s["tz"],
            "remote": f"git@github.com:{REPO}.git", "page": PAGE, "ssh_key": "/var/lib/heatpump/deploy_key"}
    (state / "config.json").write_text(json.dumps(conf, indent=1))
    for f in state.iterdir():
        f.chmod(0o600)

    # JSON is valid YAML, so names with any characters are quoted correctly
    user = {"name": "heat", "groups": "users,adm,sudo,i2c,input,gpio,netdev", "shell": "/bin/bash", "lock_passwd": True,
            "sudo": "ALL=(ALL) NOPASSWD:ALL", "ssh_authorized_keys": [(SECRETS / "admin_key.pub").read_text().strip()]}
    (boot / "user-data").write_text("#cloud-config\n" + json.dumps(
        {"hostname": "heatpump", "manage_etc_hosts": True, "timezone": s["tz"], "users": [user], "enable_ssh": True,
         "ssh_pwauth": False}, indent=1, ensure_ascii=False) + "\n")
    # Wi-Fi belongs to heatpump/net.py, cloud-init must not touch it
    (boot / "network-config").write_text('{"network": {"config": "disabled"}}\n')
    return root, boot


def customise(dev, s):
    sep = "p" if dev[-1].isdigit() else ""
    os.umask(0o022)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        root, boot = staging(tmp / "files", s)
        mnt = tmp / "mnt"
        mnt.mkdir()
        run("sudo", "mount", f"{dev}{sep}2", mnt)
        try:
            run("sudo", "mount", f"{dev}{sep}1", mnt / "boot/firmware")
            pack = subprocess.Popen(["tar", "-C", str(root), "-c", "."], stdout=subprocess.PIPE)
            run("sudo", "tar", "-C", mnt, "-x", "-p", "--no-overwrite-dir", "--no-same-owner", stdin=pack.stdout)
            run("sudo", "cp", boot / "user-data", boot / "network-config", mnt / "boot/firmware/")
            run("sudo", "tee", "-a", mnt / "boot/firmware/config.txt", input=(ROOT / "deploy/config.txt").read_text(),
                stdout=subprocess.DEVNULL)
            line = (mnt / "boot/firmware/cmdline.txt").read_text().strip()
            run("sudo", "tee", mnt / "boot/firmware/cmdline.txt", stdout=subprocess.DEVNULL,
                input=f"{line} cfg80211.ieee80211_regdom={s['country']}\n")
            run("sudo", "systemd-sysusers", f"--root={mnt}", "heatpump.conf")
            uid, gid = re.search(r"^heatpump:x:(\d+):(\d+):", (mnt / "etc/passwd").read_text(), re.M).groups()
            run("sudo", "chown", "-R", f"{uid}:{gid}", mnt / "var/lib/heatpump")
            run("sudo", "chmod", "700", mnt / "var/lib/heatpump")
            run("sudo", "systemctl", f"--root={mnt}", "--quiet", "enable", *(ROOT / "deploy/units").read_text().split())
            run("sudo", "sync", "-f", mnt)
        finally:
            run("sudo", "umount", "-R", mnt)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--test-image", type=Path, help="put our files into this image file instead of a card")
    p.add_argument("--card", metavar="/dev/sdX", help="erase this card without asking")
    a = p.parse_args()
    s = settings()
    keys(offline=bool(a.test_image))
    if a.test_image:
        dev = out("sudo", "losetup", "-fP", "--show", a.test_image)
        try:
            customise(dev, s)
        finally:
            run("sudo", "losetup", "-d", dev)
        return
    img = image()
    dev = choose_card(a.card)
    write(img, dev)
    customise(dev, s)
    print(f"\nГотово, картку можна виймати.\nWi-Fi:          HeatPump, пароль {s['ap_password']}, далі http://10.42.0.1\n"
          f"Панель:         http://heatpump.local (пароль {s['panel_password']})\n"
          f"Сторінка:       {PAGE}#k={s['data_key']}\n"
          f"Токен для ШІ:   {s['mcp_token']}\nSSH:            ssh -i secrets/admin_key heat@heatpump.local")


if __name__ == "__main__":
    main()
