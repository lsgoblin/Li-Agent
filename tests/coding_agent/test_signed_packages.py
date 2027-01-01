"""Detached Ed25519 signatures on synthetic wheels. Private keys stay in memory."""

from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

from coding_agent.host.main import app
from coding_agent.host import packages
from test_packages import make_wheel


@pytest.fixture
def signing(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(tmp_path)
    keys = [Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()]

    def signed(wheel, which=0):
        key = keys[which]
        pem, sig = tmp_path / f"publisher{which}.pub", tmp_path / f"{wheel.name}.{which}.sig"
        pem.write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        sig.write_bytes(key.sign(wheel.read_bytes()))
        return {"public_key": pem, "signature": sig}

    return signed


def test_signed_install_update_fingerprint_and_downgrade(signing, tmp_path):
    install, update = packages.install, packages.update
    first = make_wheel(tmp_path, prompts={"sample": "first"})
    second = make_wheel(tmp_path, version="2", prompts={"sample": "second"})
    verified = install(first, **signing(first), expected_sha256=sha256(first.read_bytes()).hexdigest())
    fingerprint = verified.version("1.0.0").signer_sha256
    assert len(fingerprint) == 64
    index = packages.scope_root("user") / "index.json"
    original = index.read_bytes()
    with pytest.raises(packages.PackageError, match="可信公钥"):
        update("demo-pkg", second, **signing(second, which=1))
    with pytest.raises(packages.PackageError, match="可信公钥"):
        install(second)
    with pytest.raises(packages.PackageError, match="签名"):
        update("demo-pkg", second, **signing(first))
    with pytest.raises(packages.PackageError, match="SHA-256"):
        update("demo-pkg", second, **signing(second), expected_sha256="0" * 64)
    assert index.read_bytes() == original and not (index.parent / "demo-pkg/2").exists()
    info = update("demo-pkg", second, **signing(second))
    assert info.active == "2" and info.version("2").signer_sha256 == fingerprint
    assert packages.pin("demo-pkg", "1.0.0").active == "1.0.0"


def test_require_pair_and_reject_malformed(signing, tmp_path):
    wheel = make_wheel(tmp_path, prompts={"sample": "sample"})
    options = signing(wheel)
    for name in options:
        with pytest.raises(packages.PackageError, match="同时提供"):
            packages.install(wheel, **{name: options[name]})
    options["signature"].write_bytes(bytes(64))
    with pytest.raises(packages.PackageError, match="签名"):
        packages.install(wheel, **options)
    options["public_key"].write_bytes(b"not a key")
    with pytest.raises(packages.PackageError, match="公钥"):
        packages.install(wheel, **options)
    assert not packages.scope_root("user").exists()


def test_signature_tied_to_extracted_bytes(signing, monkeypatch, tmp_path):
    first = make_wheel(tmp_path, prompts={"sample": "first"})
    second = make_wheel(tmp_path, version="2", prompts={"sample": "second"})
    before = packages.install(first, **signing(first))
    extract = packages._extract

    def change(wheel, path, destination):
        make_wheel(tmp_path, version="2", prompts={"sample": "replaced"})
        extract(wheel, path, destination)

    monkeypatch.setattr(packages, "_extract", change)
    with pytest.raises(packages.PackageError, match="已变化"):
        packages.update("demo-pkg", second, **signing(second))
    assert packages.list_packages() == (before,)
    assert not (packages.scope_root("user") / "demo-pkg/2").exists()


def test_upgrade_unsigned_and_reverify_same_version(signing, tmp_path):
    first = make_wheel(tmp_path, prompts={"sample": "first"})
    second = make_wheel(tmp_path, version="2", prompts={"sample": "second"})
    packages.install(first)
    packages.install(second)
    packages.install(second, **signing(second))
    with pytest.raises(packages.PackageError, match="回退"):
        packages.pin("demo-pkg", "1.0.0")
    assert packages.list_packages()[0].active == "2"
    assert packages.install(first, **signing(first)).active == "1.0.0"


def test_cli_signature_options(signing, tmp_path):
    wheel = make_wheel(tmp_path, prompts={"sample": "first"})
    args = signing(wheel)
    runner = CliRunner()
    command = ["packages", "install", str(wheel), "--public-key", str(args["public_key"])]
    assert runner.invoke(app, command).exit_code != 0
    ok = runner.invoke(app, [*command, "--signature", str(args["signature"])])
    assert ok.exit_code == 0, ok.output
    assert "Ed25519" in runner.invoke(app, ["packages", "list"]).output
    denied = runner.invoke(app, ["packages", "update", "demo-pkg", str(wheel)])
    assert denied.exit_code != 0 and "可信公钥" in denied.output


def test_signed_executable_update_omits_unsigned_fallback_and_rolls_back(signing, tmp_path, monkeypatch):
    extra = {"extensions/extension.py": "def register(ctx): pass\n"}
    first, second, third = [make_wheel(tmp_path, version=str(n), extra=extra) for n in (1, 2, 3)]
    packages.install(first, executable=True)
    packages.enable("demo-pkg")
    before = packages.update("demo-pkg", second, executable=True, **signing(second))
    root = packages.scope_root("user")
    [active] = packages.enabled_extensions(root)["demo-pkg"]
    assert active.directory.name == "2"

    def fail(*_):
        raise OSError("synthetic index fault")

    monkeypatch.setattr(packages, "_write_index", fail)
    with pytest.raises(packages.PackageError, match="回滚"):
        packages.update("demo-pkg", third, executable=True, **signing(third))
    assert packages.list_packages() == (before,)
    assert not (root / "demo-pkg/3").exists()
    assert packages.enabled_extensions(root)["demo-pkg"] == (active,)
