"""本地 wheel 资源包的安装、启用、固定、更新与移除。

包是本地 wheel，提取 ``skills/``、``prompts/`` 和显式选择的扩展入口。
安装过程不导入代码或运行构建脚本。安装结果按用户或项目作用域保存，并以索引记录来源、
版本和资源种类；索引与包目录的写入保持原子或可回滚，失败不影响其他包。
"""

from __future__ import annotations

from io import BytesIO
import json
import os
import re
import shutil
import uuid
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.parser import Parser
from hashlib import sha256
from pathlib import Path, PurePosixPath

from coding_agent.host.config import project_root
from coding_agent.plugin_runtime.discovery import MAX_EXTENSION_BYTES

from coding_agent.host.disk import exclusive_file_lock, staged_write

SCOPES = ("user", "project")
RESOURCE_KINDS = ("skills", "prompts")
PACKAGE_EXTENSION = "extensions/extension.py"
INDEX_VERSION = 1
MAX_WHEEL_BYTES = 64 * 1024 * 1024
MAX_INDEX_BYTES = 512 * 1024
MAX_ARCHIVE_ENTRIES = 5000
MAX_RESOURCE_BYTES = 16 * 1024 * 1024
MAX_RESOURCE_FILES = 2000
MAX_RESOURCE_FILE_BYTES = 4 * 1024 * 1024

_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_VERSION = re.compile(r"[0-9][0-9A-Za-z._+!-]{0,63}")


class PackageError(ValueError):
    """包管理操作失败；调用方据此返回非零退出码，不影响已安装内容。"""


@dataclass(frozen=True)
class PackageVersion:
    version: str
    source: str
    sha256: str
    installed_at: str
    resources: tuple[str, ...]
    present: bool
    executable: bool = False
    signer_sha256: str | None = None


@dataclass(frozen=True)
class PackageInfo:
    name: str
    active: str
    scope: str
    versions: tuple[PackageVersion, ...]
    enabled: bool = False

    def version(self, value: str) -> PackageVersion | None:
        return next((item for item in self.versions if item.version == value), None)


@dataclass(frozen=True)
class PackageEntry:
    directory: Path
    fingerprint: str


def normalize_name(name: str) -> str:
    """按 PEP 503 规范分发名；同时限制为本产品可安全用作目录名的子集。"""
    value = re.sub(r"[-_.]+", "-", str(name).strip()).lower()
    if not _NAME.fullmatch(value) or len(value) > 64:
        raise PackageError(f"包名不合法：{name!r}；须为字母、数字和连字符，最长 64 字符。")
    return value


def scope_root(scope: str, workspace: Path | None = None) -> Path:
    if scope not in SCOPES:
        raise PackageError(f"作用域必须是 {' 或 '.join(SCOPES)}：{scope!r}")
    if scope == "user":
        return Path.home() / ".coding-agent/packages"
    base = Path(workspace if workspace is not None else Path.cwd())
    try:
        base = base.expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise PackageError(f"工作区不存在：{base}") from None
    if not base.is_dir():
        raise PackageError(f"工作区必须是目录：{base}")
    return project_root(base) / ".coding-agent/packages"


def _empty_index() -> dict:
    return {"version": INDEX_VERSION, "packages": {}}


def _validate_index(value: object, path: Path) -> dict:
    if not isinstance(value, dict) or value.get("version") != INDEX_VERSION:
        raise PackageError(f"包索引版本不支持：{path}")
    packages = value.get("packages")
    if not isinstance(packages, dict):
        raise PackageError(f"包索引缺少 packages 映射：{path}")
    for name, record in packages.items():
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise PackageError(f"包索引包含非法名称：{path}")
        if not isinstance(record, dict) or not isinstance(record.get("active"), str):
            raise PackageError(f"包索引条目无效：{name}（{path}）")
        if type(record.get("enabled", False)) is not bool:
            raise PackageError(f"包索引启用状态无效：{name}（{path}）")
        versions = record.get("versions")
        if not isinstance(versions, dict) or record["active"] not in versions:
            raise PackageError(f"包索引条目缺少活动版本：{name}（{path}）")
        for version, meta in versions.items():
            if not isinstance(version, str) or not _VERSION.fullmatch(version):
                raise PackageError(f"包索引版本号无效：{name}（{path}）")
            if not isinstance(meta, dict):
                raise PackageError(f"包索引版本条目无效：{name} {version}（{path}）")
            for key in ("source", "sha256", "installed_at"):
                if not isinstance(meta.get(key), str) or not meta[key]:
                    raise PackageError(f"包索引缺少 {key}：{name} {version}（{path}）")
            for field in ("sha256", "tree_sha256", "signer_sha256"):
                if field in meta and (not isinstance(meta[field], str) or not re.fullmatch("[0-9a-f]{64}", meta[field])):
                    raise PackageError("包索引摘要格式无效。")
            resources = meta.get("resources")
            if (not isinstance(resources, list)
                    or any(not isinstance(item, str) or item not in RESOURCE_KINDS for item in resources)):
                raise PackageError(f"包索引资源种类无效：{name} {version}（{path}）")
            if "extension_sha256" in meta and (not isinstance(meta["extension_sha256"], str)
                    or not re.fullmatch(r"[a-f0-9]{64}", meta["extension_sha256"])):
                raise PackageError(f"包索引扩展入口指纹无效：{name} {version}（{path}）")
        active_signer = versions[record["active"]].get("signer_sha256")
        if any(m.get("signer_sha256") not in (None, active_signer) for m in versions.values()):
            raise PackageError("包索引签名来源不一致。")
        fallbacks = record.get("fallbacks", [])
        if not isinstance(fallbacks, list) or any(
            not isinstance(item, str) or item not in versions or "extension_sha256" not in versions[item]
            or versions[item].get("signer_sha256") != active_signer
            for item in fallbacks
        ):
            raise PackageError(f"包索引回退版本无效：{name}（{path}）")
    return value


def read_index(root: Path) -> dict:
    path = root / "index.json"
    if root.resolve() != root or path.is_symlink() or (path.exists() and not path.is_file()):
        raise PackageError("包索引路径已重定向或无效。")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_INDEX_BYTES + 1)
    except FileNotFoundError:
        return _empty_index()
    except OSError as exc:
        raise PackageError(f"包索引无法读取：{path}（{type(exc).__name__}）") from exc
    if len(data) > MAX_INDEX_BYTES:
        raise PackageError(f"包索引超过 {MAX_INDEX_BYTES} 字节：{path}")
    try:
        value = json.loads(data.decode("utf-8-sig"))
    except (UnicodeError, ValueError, RecursionError):
        raise PackageError(f"包索引格式错误：{path}") from None
    return _validate_index(value, path)


def _write_index(root: Path, index: dict) -> None:
    target = root / "index.json"
    content = (json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if len(content) > MAX_INDEX_BYTES:
        raise PackageError(f"包索引超过 {MAX_INDEX_BYTES} 字节：{target}")
    with staged_write(target, content) as temporary:
        os.replace(temporary, target)


@contextmanager
def _edit_index(root: Path):
    if root.resolve() != root or any((root / p).is_symlink() for p in (".index.lock", "index.json", ".staging", ".trash")):
        raise PackageError("包目录或索引路径已重定向。")
    root.mkdir(parents=True, exist_ok=True)
    try:
        with exclusive_file_lock(root / ".index.lock", "包索引正在被另一个进程更新，请重试。"):
            yield read_index(root)
    except RuntimeError as exc:
        raise PackageError(str(exc)) from exc


def _read_verification_file(path, limit):
    path = Path(path).expanduser()
    try:
        if path.is_symlink() or not path.is_file():
            raise PackageError("验签文件必须是本地普通文件。")
        with path.open("rb") as stream:
            value = stream.read(limit + 1)
    except OSError:
        raise PackageError("无法读取验签文件。") from None
    if not value or len(value) > limit:
        raise PackageError("验签文件长度无效。")
    return value


def _verify_signature(content, public_key, signature):
    if public_key is None and signature is None:
        return None
    if public_key is None or signature is None:
        raise PackageError("--public-key 与 --signature 必须同时提供。")
    try:
        from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        raise PackageError("验签需要 cryptography，未安装或无法加载，已拒绝安装包。") from None
    pem = _read_verification_file(public_key, 4096)
    proof = _read_verification_file(signature, 64)
    try:
        key = serialization.load_pem_public_key(pem)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError
        canonical = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        if pem.strip().replace(b"\r\n", b"\n") != canonical.strip():
            raise ValueError
        key.verify(proof, content)
        der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    except (ValueError, InvalidSignature, UnsupportedAlgorithm):
        raise PackageError("Ed25519 公钥或分离签名无效。") from None
    return sha256(der).hexdigest()


@dataclass(frozen=True)
class _Wheel:
    name: str
    version: str
    digest: str
    entries: tuple[zipfile.ZipInfo, ...]
    extension_sha256: str | None
    signer_sha256: str | None

    @property
    def resources(self) -> tuple[str, ...]:
        return tuple(sorted({PurePosixPath(info.filename).parts[0] for info in self.entries
                             if info.filename != PACKAGE_EXTENSION}))


def _entry_path(name: str) -> tuple[str, ...]:
    if "\\" in name or "\x00" in name:
        raise PackageError(f"安装包路径不合法：{name!r}")
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(part in ("", ".", "..") for part in path.parts):
        raise PackageError(f"安装包路径越界：{name!r}")
    if ":" in path.parts[0]:
        raise PackageError(f"安装包路径不合法：{name!r}")
    return path.parts


def _inspect(path: Path, *, executable: bool, public_key=None, signature=None, expected_sha256=None) -> _Wheel:
    try:
        stat = path.stat()
    except OSError:
        raise PackageError(f"安装包不存在或无法读取：{path}") from None
    if not path.is_file() or path.suffix.lower() != ".whl":
        raise PackageError(f"只支持本地 .whl 安装包：{path}")
    if stat.st_size > MAX_WHEEL_BYTES:
        raise PackageError(f"安装包超过 {MAX_WHEEL_BYTES} 字节：{path}")
    with path.open("rb") as stream:
        content = stream.read(MAX_WHEEL_BYTES + 1)
    if len(content) > MAX_WHEEL_BYTES:
        raise PackageError("安装包超出大小限制。")
    # Verify and inspect one immutable snapshot. Extraction rechecks the same digest.
    digest = sha256(content).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise PackageError("安装包与指定 SHA-256 不符。")
    signer = _verify_signature(content, public_key, signature)
    if not zipfile.is_zipfile(BytesIO(content)):
        raise PackageError(f"安装包不是有效的 wheel（ZIP）：{path}")
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise PackageError(f"安装包条目超过 {MAX_ARCHIVE_ENTRIES}：{path}")
            metadata = [info for info in infos
                        if info.filename.count("/") == 1 and info.filename.endswith(".dist-info/METADATA")]
            if len(metadata) != 1:
                raise PackageError("wheel 必须包含且仅包含一个 .dist-info/METADATA。")
            if metadata[0].file_size > MAX_RESOURCE_FILE_BYTES:
                raise PackageError("wheel METADATA 过大。")
            raw = archive.read(metadata[0])
            message = Parser().parsestr(raw.decode("utf-8", "replace"))
            name = message.get("Name")
            version = message.get("Version")
            if not isinstance(name, str) or not isinstance(version, str):
                raise PackageError("wheel METADATA 缺少 Name 或 Version。")
            normalized = normalize_name(name)
            version = version.strip()
            if not _VERSION.fullmatch(version):
                raise PackageError(f"wheel 版本号不合法：{version!r}")
            entries = []
            seen: set[str] = set()
            total = 0
            extension_sha256 = None
            for info in infos:
                if info.is_dir():
                    continue
                parts = _entry_path(info.filename)
                is_extension = executable and info.filename == PACKAGE_EXTENSION
                if parts[0] not in RESOURCE_KINDS and not is_extension:
                    continue
                if len(parts) < 2:
                    raise PackageError(f"资源路径缺少文件名：{info.filename}")
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise PackageError(f"安装包不允许链接资源：{info.filename}")
                key = info.filename.casefold()
                if key in seen:
                    raise PackageError(f"安装包包含重复资源路径：{info.filename}")
                seen.add(key)
                if is_extension:
                    if info.file_size > MAX_EXTENSION_BYTES:
                        raise PackageError(f"包扩展入口超过 {MAX_EXTENSION_BYTES} 字节。")
                    source = archive.read(info)
                    try:
                        compile(source, PACKAGE_EXTENSION, "exec", dont_inherit=True)
                    except (SyntaxError, ValueError, OverflowError) as exc:
                        raise PackageError(f"包扩展入口无法编译（{type(exc).__name__}）。") from None
                    extension_sha256 = sha256(source).hexdigest()
                if info.file_size > MAX_RESOURCE_FILE_BYTES:
                    raise PackageError(f"资源文件过大：{info.filename}")
                total += info.file_size
                if total > MAX_RESOURCE_BYTES:
                    raise PackageError(f"静态资源超过 {MAX_RESOURCE_BYTES} 字节：{path}")
                entries.append(info)
            if executable and extension_sha256 is None:
                raise PackageError(f"可执行包缺少入口 {PACKAGE_EXTENSION}。")
            if not entries:
                raise PackageError("安装包不含受支持的静态资源（skills/ 或 prompts/）。")
            if len(entries) > MAX_RESOURCE_FILES:
                raise PackageError(f"静态资源文件超过 {MAX_RESOURCE_FILES}：{path}")
    except PackageError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
        raise PackageError(f"安装包读取失败：{path}（{type(exc).__name__}）") from exc
    return _Wheel(normalized, version, digest, tuple(entries), extension_sha256, signer)


def _extract(wheel: _Wheel, path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    base = destination.resolve()
    try:
        with path.open("rb") as stream:
            content = stream.read(MAX_WHEEL_BYTES + 1)
        if len(content) > MAX_WHEEL_BYTES or sha256(content).hexdigest() != wheel.digest:
            raise PackageError("安装包在检查后已变化。")
        with zipfile.ZipFile(BytesIO(content)) as archive:
            for info in wheel.entries:
                target = destination.joinpath(*PurePosixPath(info.filename).parts)
                if not target.resolve().is_relative_to(base):
                    raise PackageError(f"安装包路径越界：{info.filename}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info.filename) as source, target.open("wb") as sink:
                    if info.filename == PACKAGE_EXTENSION:
                        code = source.read(MAX_EXTENSION_BYTES + 1)
                        if sha256(code).hexdigest() != wheel.extension_sha256:
                            raise PackageError("安装时包扩展入口内容已变化。")
                        sink.write(code)
                    else:
                        shutil.copyfileobj(source, sink, 1024 * 1024)
    except PackageError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise PackageError(f"安装包解压失败：{path}（{type(exc).__name__}）") from exc


def _tree_digest(root: Path) -> str:
    """只信任安装时登记的普通文件集合。路径长度和文件摘要均参与计算。"""
    if root.resolve(strict=True) != root or not root.is_dir():
        raise PackageError("包目录已重定向。")
    digest = sha256()
    size = entries = 0
    pending = [root]
    files = []
    while pending:
        for path in pending.pop().iterdir():
            entries += 1
            if entries > MAX_ARCHIVE_ENTRIES or path.is_symlink():
                raise PackageError("包目录包含链接或条目过多。")
            if path.is_dir():
                pending.append(path)
            elif path.is_file() and path.stat().st_nlink == 1:
                files.append(path)
            else:
                raise PackageError("包目录包含异常文件。")
    for path in sorted(files):
        name = path.relative_to(root).as_posix().encode()
        with path.open("rb") as stream:
            data = stream.read(MAX_RESOURCE_FILE_BYTES + 1)
        size += len(data)
        if len(data) > MAX_RESOURCE_FILE_BYTES or size > MAX_RESOURCE_BYTES + MAX_EXTENSION_BYTES:
            raise PackageError("包目录超出容量限制。")
        digest.update(len(name).to_bytes(4, "big") + name + sha256(data).digest())
    return digest.hexdigest()


def _verify_tree(root: Path, meta: dict) -> None:
    try:
        if _tree_digest(root) == meta.get("tree_sha256"):
            return
    except (OSError, RuntimeError, UnicodeError):
        pass
    raise PackageError("包目录内容已变化或缺少安装摘要，请检查来源后移除并重新安装。")


def _info(root: Path, name: str, record: dict, scope: str) -> PackageInfo:
    versions = tuple(
        PackageVersion(
            version=version,
            source=meta["source"],
            sha256=meta["sha256"],
            installed_at=meta["installed_at"],
            resources=tuple(meta["resources"]),
            present=(root / name / version).is_dir(),
            executable="extension_sha256" in meta,
            signer_sha256=meta.get("signer_sha256"),
        )
        for version, meta in sorted(record["versions"].items(), key=lambda item: item[0])
    )
    return PackageInfo(name, record["active"], scope, versions, record.get("enabled", False))


def _select_version(record: dict, version: str) -> None:
    previous = record["active"]
    if record.get("enabled"):
        if "extension_sha256" not in record["versions"][version]:
            raise PackageError("已启用的可执行包需要选择带扩展入口的版本。")
        prior = record.get("fallbacks", [])
        if "extension_sha256" in record["versions"][previous]:
            prior = [previous, *prior]
        signer = record["versions"][version].get("signer_sha256")
        record["fallbacks"] = [item for item in dict.fromkeys(prior)
                               if item != version and record["versions"][item].get("signer_sha256") == signer]
    record["active"] = version


def install(wheel: str | Path, *, scope: str = "user", workspace: Path | str | None = None,
            expect_name: str | None = None, executable: bool = False,
            expected_sha256: str | None = None, public_key: str | Path | None = None,
            signature: str | Path | None = None) -> PackageInfo:
    """安装或升级一个本地 wheel；同版本同内容幂等，其他冲突不改动现有内容。"""
    root = scope_root(scope, Path(workspace) if workspace is not None else None)
    path = Path(wheel).expanduser()
    package = _inspect(path, executable=executable, public_key=public_key, signature=signature,
                       expected_sha256=expected_sha256)
    if expect_name is not None and normalize_name(expect_name) != package.name:
        raise PackageError(f"安装包名称 {package.name} 与指定的 {normalize_name(expect_name)} 不一致。")
    source_path = str(path.resolve())
    with _edit_index(root) as index:
        record = index["packages"].get(package.name)
        if expect_name is not None and record is None:
            raise PackageError(f"未安装扩展包：{package.name}")
        if record is not None:
            signer = record["versions"][record["active"]].get("signer_sha256")
            if signer and signer != package.signer_sha256:
                raise PackageError("已验签的包只接受同一可信公钥签名的安装包。")
        if record is not None and record.get("enabled") and not executable:
            raise PackageError("已启用的可执行包需要使用 --executable 更新或重装。")
        target = root / package.name / package.version
        if target.resolve() != target:
            raise PackageError("包版本路径已重定向。")
        if record is not None and package.version in record["versions"]:
            existing = record["versions"][package.version]
            if existing["sha256"] != package.digest:
                raise PackageError(f"{package.name} {package.version} 已安装且内容不同；请使用新版本或先移除。")
            if existing.get("extension_sha256") != package.extension_sha256:
                raise PackageError("同版本的安装模式不同；请使用新版本或先移除。")
            if target.is_dir():
                _verify_tree(target, existing)
                first_signature = package.signer_sha256 and "signer_sha256" not in existing
                if first_signature:
                    existing["signer_sha256"] = package.signer_sha256
                if record["active"] != package.version or first_signature:
                    _select_version(record, package.version)
                    _write_index(root, index)
                return _info(root, package.name, record, scope)
            if target.exists():
                raise PackageError(f"包目录异常，无法修复：{target}；请检查后移除。")
        elif target.exists():
            raise PackageError(f"包目录已存在但未登记：{target}；请检查后移除。")
        staging = root / ".staging" / uuid.uuid4().hex
        try:
            _extract(package, path, staging)
            tree_digest = _tree_digest(staging)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, target)
        except PackageError:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise PackageError(f"安装包写入失败：{path}（{type(exc).__name__}）") from exc

        versions = dict(record["versions"]) if record is not None else {}
        versions[package.version] = {
            "source": source_path,
            "sha256": package.digest,
            "tree_sha256": tree_digest,
            "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "resources": list(package.resources),
        }
        if package.signer_sha256:
            versions[package.version]["signer_sha256"] = package.signer_sha256
        if package.extension_sha256 is not None:
            versions[package.version]["extension_sha256"] = package.extension_sha256
        updated = {**(record or {"active": package.version}), "versions": versions}
        _select_version(updated, package.version)
        index["packages"][package.name] = updated
        try:
            _write_index(root, index)
        except (OSError, ValueError, RuntimeError) as exc:
            shutil.rmtree(target, ignore_errors=True)
            raise PackageError(f"包索引写入失败，已回滚本次安装：{exc}") from exc
        return _info(root, package.name, updated, scope)


def update(name: str, wheel: str | Path, *, scope: str = "user",
           workspace: Path | str | None = None, executable: bool = False,
           expected_sha256: str | None = None, public_key: str | Path | None = None,
           signature: str | Path | None = None) -> PackageInfo:
    return install(wheel, scope=scope, workspace=workspace, expect_name=name, executable=executable,
                   expected_sha256=expected_sha256, public_key=public_key, signature=signature)


@contextmanager
def _edit_package(key, scope, workspace):
    root = scope_root(scope, Path(workspace) if workspace is not None else None)
    with _edit_index(root) as index:
        record = index["packages"].get(key)
        if record is None:
            raise PackageError(f"未安装扩展包：{key}")
        yield root, index, record


def enable(name: str, *, scope: str = "user", workspace: Path | str | None = None) -> PackageInfo:
    key = normalize_name(name)
    with _edit_package(key, scope, workspace) as (root, index, record):
        meta = record["versions"][record["active"]]
        if "extension_sha256" not in meta:
            raise PackageError(f"{key} 的活动版本没有已安装的可执行入口。")
        _verify_tree(root / key / record["active"], meta)
        if not record.get("enabled"):
            record["enabled"] = True
            _write_index(root, index)
        return _info(root, key, record, scope)


def enabled_extensions(root: Path) -> dict[str, tuple[PackageEntry, ...]]:
    """返回已启用包的活动入口及此前已启用的回退版本。"""
    found = {}
    for name, record in sorted(read_index(root)["packages"].items()):
        if not record.get("enabled"):
            continue
        candidates = dict.fromkeys((record["active"], *record.get("fallbacks", ())))
        versions = record["versions"]
        found[name] = tuple(PackageEntry(root / name / version, versions[version]["extension_sha256"])
                            for version in candidates if "extension_sha256" in versions[version])
    return found


def pin(name: str, version: str, *, scope: str = "user",
        workspace: Path | str | None = None) -> PackageInfo:
    key = normalize_name(name)
    if not isinstance(version, str) or not _VERSION.fullmatch(version.strip()):
        raise PackageError(f"版本号不合法：{version!r}")
    version = version.strip()
    with _edit_package(key, scope, workspace) as (root, index, record):
        if version not in record["versions"]:
            available = "、".join(sorted(record["versions"])) or "无"
            raise PackageError(f"{key} 未安装版本 {version}；可用版本：{available}")
        if not (root / key / version).is_dir():
            raise PackageError(f"{key} {version} 的包目录缺失，请重新安装。")
        signer = record["versions"][record["active"]].get("signer_sha256")
        if signer and signer != record["versions"][version].get("signer_sha256"):
            raise PackageError("不能回退到未通过同一公钥验签的版本。")
        _verify_tree(root / key / version, record["versions"][version])
        _select_version(record, version)
        _write_index(root, index)
        return _info(root, key, record, scope)


def remove(name: str, *, scope: str = "user",
           workspace: Path | str | None = None) -> PackageInfo:
    key = normalize_name(name)
    with _edit_package(key, scope, workspace) as (root, index, record):
        info = _info(root, key, record, scope)
        package_dir = root / key
        trash = root / ".trash" / uuid.uuid4().hex
        moved = False
        if package_dir.exists():
            trash.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.replace(package_dir, trash)
                moved = True
            except OSError as exc:
                raise PackageError(f"包目录无法移走：{package_dir}（{type(exc).__name__}）") from exc
        del index["packages"][key]
        try:
            _write_index(root, index)
        except (OSError, ValueError, RuntimeError) as exc:
            if moved:
                os.replace(trash, package_dir)
            raise PackageError(f"包索引写入失败，已保留原包：{exc}") from exc
        if moved:
            shutil.rmtree(trash, ignore_errors=True)
        return info


def list_packages(*, scope: str = "user",
                  workspace: Path | str | None = None) -> tuple[PackageInfo, ...]:
    root = scope_root(scope, Path(workspace) if workspace is not None else None)
    index = read_index(root)
    return tuple(_info(root, name, index["packages"][name], scope)
                 for name in sorted(index["packages"]))


def resource_dirs(root: Path, kind: str) -> tuple[Path, ...]:
    """返回某作用域包目录中当前活动版本的资源目录；单个条目失效时跳过。"""
    if kind not in RESOURCE_KINDS:
        raise ValueError(f"不支持的静态资源种类：{kind}")
    try:
        index = read_index(root)
    except (PackageError, OSError):
        return ()
    found = []
    for name in sorted(index["packages"]):
        record = index["packages"][name]
        try:
            version = record["active"]
            meta = record["versions"][version]
            if kind not in meta["resources"]:
                continue
            _verify_tree(root / name / version, meta)
            directory = root / name / version / kind
            if directory.is_dir():
                found.append(directory)
        except (KeyError, TypeError, OSError, PackageError):
            continue
    return tuple(found)
