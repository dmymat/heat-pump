"""Unpacks the exact library files from wheels.lock. No pip needed; used on the PC and on the Raspberry."""
import hashlib
import io
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path


def ensure(lock: Path, root: Path) -> Path:
    """Return root/<hash of the lock file>, downloading it if it is not there yet."""
    text = lock.read_text()
    target = root / hashlib.sha256(text.encode()).hexdigest()[:16]
    if target.exists():
        return target
    tmp = root / "unpacking"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        url, digest = line.split()
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=60) as r:
                    blob = r.read()
                break
            except OSError:
                if attempt == 2:
                    raise
        if hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError(f"checksum does not match: {url}")
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            z.extractall(tmp)
    tmp.rename(target)
    return target


if __name__ == "__main__":
    print(ensure(Path(sys.argv[1]), Path(sys.argv[2])))
