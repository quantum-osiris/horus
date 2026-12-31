# SPDX-License-Identifier: Apache-2.0
"""Run installed Linux x64 regressions. Invoke with a disposable, external venv.

The Node executable lives temporarily in the existing read-only Python prefix.
No sandbox bind, network exception, host fallback or global install is added.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from horus.sandbox_os import run_in_os_sandbox

# Linux x64 executable digests, not archive digests. The upstream Node release
# and actions/node-versions 24.22.3-43134179821 ship identical bin/node bytes.
NODE_SHA256 = frozenset({
    "a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01",  # upstream / Actions
    "acbe4b8d9153b841ed0697cbfc4f93e767386620edb745ab9358306c0a6f31aa",  # original local toolchain
})
NODE_VERSION = "v24.22.3"
ROOT = Path(__file__).resolve().parents[1]


def main(args: list[str]) -> int:
    prefix = Path(sys.prefix).resolve()
    if prefix == Path(sys.base_prefix).resolve() or prefix.is_relative_to(ROOT):
        raise SystemExit("Install HORUS editable in a dedicated venv outside the source tree.")
    node = shutil.which("node")
    if not node or not shutil.which("systemd-analyze"):
        raise SystemExit("Require Linux x64 Node 24.22.3 and systemd-analyze on the host.")
    with (
        tempfile.TemporaryDirectory(dir=prefix, prefix="test-node-") as tools,
        tempfile.TemporaryDirectory(prefix="horus-test-") as private,
    ):
        binary = Path(tools) / "node"
        shutil.copyfile(node, binary)
        with binary.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest not in NODE_SHA256:
                raise SystemExit(f"Refusing unpinned Node executable (sha256 {digest})")
        binary.chmod(0o500)
        home, runtime, tmp, probe = [Path(private) / s for s in ("home", "xdg", "tmp", "probe")]
        for directory in (home, runtime, tmp, probe):
            directory.mkdir(mode=0o700)
        env = {
            "HOME": str(home), "XDG_RUNTIME_DIR": str(runtime), "TMPDIR": str(tmp),
            "HORUS_HOME": str(home / "horus-state"), "LANG": "C.UTF-8",
            "PATH": f"{tools}:{prefix}/bin:/usr/local/bin:/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test", "GIT_COMMITTER_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@invalid.test", "GIT_COMMITTER_EMAIL": "test@invalid.test",
        }
        rc, out, err, meta = run_in_os_sandbox(
            ["node", "-p", "process.execPath+' '+process.version"],
            probe, env=env, require_os_sandbox=True, allow_network=False, workspace_read_only=True,
        )
        if (rc or out.strip() != f"{binary} {NODE_VERSION}" or not meta["network_isolated"]
                or not meta["pid_isolated"] or meta["sandbox_mode"] != "bwrap_isolated"):
            raise SystemExit(f"Isolated Node check failed: {rc} {out} {err} {meta}")
        print(f"Verified {NODE_VERSION} sha256={digest} {meta['sandbox_mode']} "
              "pid_isolated=true network_isolated=true XDG_RUNTIME_DIR=private", flush=True)
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             "--ignore=tests/test_s3_browser_desktop.py", "-ra", "-o", "addopts=", *args],
            env=env, cwd=ROOT, check=False,
        ).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
