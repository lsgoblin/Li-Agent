"""Compare a pair of release archives with the tracked three-package source tree."""

import argparse
from io import BytesIO
from pathlib import Path
import stat
import subprocess
import tarfile
import zipfile


PACKAGES = {"agent_ai", "agent_core", "coding_agent"}
DIRECTORIES = {"host", "plugin_runtime", "plugins", "bundles", "profiles"}
ENTRIES = {"sdk.py", "__main__.py"}


def sources(members, prefix):
    """Compare archive contents directly, without extracting or importing them."""
    files = {}
    top = {}
    for name, directory, read in members:
        if not name.startswith(prefix):
            continue
        relative = name.removeprefix(prefix)
        package, _, rest = relative.partition("/")
        if package not in PACKAGES:
            continue
        if package == "coding_agent" and rest:
            key, _, suffix = rest.partition("/")
            kind = bool(suffix) or directory
            if top.setdefault(key, kind) != kind:
                raise ValueError(f"文件和目录冲突 {relative}")
        if not directory:
            if relative in files:
                raise ValueError(f"重复条目 {relative}")
            files[relative] = read()
    if {k for k, v in top.items() if v} != DIRECTORIES or {k for k, v in top.items() if not v} != ENTRIES:
        raise ValueError(f"应用顶层不匹配 {sorted(top)}")
    return files


def tar_members(archive):
    for entry in archive:
        if not (entry.isdir() or entry.isfile()):
            raise ValueError(f"拒绝链接和特殊文件 {entry.name}")
        yield entry.name, entry.isdir(), lambda: archive.extractfile(entry).read()


def wheel_members(archive):
    for entry in archive.infolist():
        if stat.S_ISLNK(entry.external_attr >> 16):
            raise ValueError(f"拒绝链接 {entry.filename}")
        yield entry.filename, entry.is_dir(), lambda: archive.read(entry)


def check(ref, sdist, wheel):
    data = subprocess.check_output(["git", "archive", "--format=tar", ref, "src"],
                                   cwd=Path(__file__).resolve().parents[1])
    with tarfile.open(fileobj=BytesIO(data)) as archive:
        tracked = sources(tar_members(archive), "src/")
    with tarfile.open(sdist) as archive:
        roots = {entry.name.split("/", 1)[0] for entry in archive}
        if len(roots) != 1:
            raise ValueError("源码包必须只有一个根目录")
        source = sources(tar_members(archive), roots.pop() + "/src/")
    with zipfile.ZipFile(wheel) as archive:
        installed = sources(wheel_members(archive), "")
    for kind, files in (("sdist", source), ("wheel", installed)):
        differences = sorted(k for k in files.keys() | tracked.keys() if files.get(k) != tracked.get(k))
        if differences:
            raise ValueError(f"{kind} 与 Git 源文件不一致 {differences}")
    manifests = sum(path.endswith("/plugin.toml") for path in tracked)
    print(f"{ref} / sdist / wheel 顶层七项，{len(tracked)} 个文件一致，含 {manifests} 份插件清单")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdist", type=Path)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--ref", default="HEAD")
    args = parser.parse_args()
    check(args.ref, args.sdist, args.wheel)
