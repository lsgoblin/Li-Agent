"""Give removal probes the installed dependencies with exactly one application tree."""

from pathlib import Path
import shutil
import sysconfig

from coding_agent.plugin_runtime.installation import INSTALL


def copy_installation(destination):
    for package in ("agent_ai", "agent_core", "coding_agent"):
        shutil.copytree(INSTALL.parent / package, destination / package,
                        ignore=shutil.ignore_patterns("__pycache__"))

    # -I -S disables editable .pth files and installed packages. For a wheel,
    # dependencies can share site-packages with the very installation under test.
    dependencies = destination / "dependencies"
    dependencies.mkdir()
    for lib in {Path(sysconfig.get_path(key)) for key in ("purelib", "platlib")}:
        for source in lib.iterdir():
            target = dependencies / source.name
            if source.name in ("coding_agent", "agent_ai", "agent_core") or target.exists():
                continue
            if source.name.startswith((".", "__pycache__")) or source.suffix == ".pth":
                continue
            try:
                target.symlink_to(source, target_is_directory=source.is_dir())
            except OSError:  # Windows without permissions for symbolic links
                (shutil.copytree if source.is_dir() else shutil.copy2)(source, target)
    return destination / "coding_agent"
