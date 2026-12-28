"""Pushes encrypted files to GitHub without a working copy.

Branch `live`: one commit, replaced every time, so the repository does not grow.
Branch `data`: one commit a day with the finished day and the index.
"""
import logging
import os
import subprocess
from pathlib import Path

from . import box, report

log = logging.getLogger("publish")
WHO = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER")
       for k, v in (("NAME", "heat-pump-bot"), ("EMAIL", "bot@heat-pump.invalid"))}


class Publisher:
    def __init__(self, store, repo_dir, remote, key, ssh_key=None):
        self.store, self.dir, self.remote, self.key = store, Path(repo_dir), remote, key
        self.env = {**os.environ, **WHO, "GIT_TERMINAL_PROMPT": "0"}
        if ssh_key:
            self.env["GIT_SSH_COMMAND"] = (f"ssh -i {ssh_key} -o IdentitiesOnly=yes -o ConnectTimeout=20 "
                                           f"-o StrictHostKeyChecking=yes -o UserKnownHostsFile={Path(ssh_key).parent}/known_hosts")

    def _git(self, *args, data=None, env=None):
        r = subprocess.run(["git", *args], cwd=self.dir, input=data, env={**self.env, **(env or {})},
                           capture_output=True, timeout=180)
        if r.returncode:
            raise RuntimeError(f"git {args[0]}: {r.stderr.decode(errors='replace').strip()[-300:]}")
        return r.stdout.decode().strip()

    def _blob(self, name, obj):
        return self._git("hash-object", "-w", "--stdin", data=box.seal(self.key, name, obj))

    def push(self, now, tz):
        """Build, encrypt and push. Raises on failure; the next call simply tries again."""
        if not (self.dir / "HEAD").exists():        # not in __init__: git is installed after the first boot
            self.dir.mkdir(parents=True, exist_ok=True)
            self._git("init", "-q", "--bare", ".")
        files = report.build(self.store, now, tz)
        live = self._git("mktree", data=f"100644 blob {self._blob('live', files.pop('live'))}\tlive.enc\n".encode())
        commit = self._git("commit-tree", live, "-m", "live")
        self._git("push", "-q", "--force", self.remote, f"{commit}:refs/heads/live")
        if files:
            self._push_days(files)
            index = files["index"]["days"]
            self.store.set("summaries", index)
            self.store.set("published_days", [d["day"] for d in index])
        self.store.set("last_push", int(now))
        if self.store.get("gc_day") != int(now // 86400):  # replaced live commits pile up locally
            self._git("gc", "-q", "--prune=now")
            self.store.set("gc_day", int(now // 86400))

    def _push_days(self, files):
        exists = self._git("ls-remote", self.remote, "refs/heads/data")
        parent = []
        env = {"GIT_INDEX_FILE": str(self.dir / "data.index")}
        self._git("read-tree", "--empty", env=env)
        if exists:
            self._git("fetch", "-q", "--depth=1", self.remote, "+refs/heads/data:refs/heads/data")
            parent = ["-p", self._git("rev-parse", "refs/heads/data")]
            self._git("read-tree", "refs/heads/data", env=env)
        for name, obj in files.items():
            self._git("update-index", "--add", "--cacheinfo", f"100644,{self._blob(name, obj)},{name}.enc", env=env)
        tree = self._git("write-tree", env=env)
        commit = self._git("commit-tree", tree, *parent, "-m", "day")
        self._git("push", "-q", self.remote, f"{commit}:refs/heads/data")
        self._git("update-ref", "refs/heads/data", commit)
