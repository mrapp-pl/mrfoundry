"""Hatchling build hook of mrf-app: compile the Qt translations (``.ts`` -> ``.qm``).

The ``.qm`` files are not committed (they are git-ignored build output). This hook builds
them next to their ``.ts`` sources for every wheel build of mrf-app, standard and editable,
so ``uv sync`` (which installs the package as an editable wheel) leaves them in the source
tree and a standard wheel ships them (``artifacts`` in ``pyproject.toml``, because hatchling
leaves out git-ignored files by default).

Hatchling custom build hooks: https://hatch.pypa.io/latest/plugins/build-hook/custom/ and
https://hatch.pypa.io/latest/plugins/build-hook/reference/. ``pyside6-lrelease`` comes from
``PySide6-Essentials`` in ``[build-system] requires``. The compile code lives in
``mrfoundry/app/translation_build.py``, loaded here by file path (the package itself is not
importable in the isolated build environment).
"""

import importlib.util
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

_APP_DIR = Path("src") / "mrfoundry" / "app"


class TranslationsBuildHook(BuildHookInterface):  # type: ignore[misc]
    """Compile every ``.ts`` file of ``src/mrfoundry/app/i18n`` before the wheel is built."""

    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        app_dir = Path(self.root) / _APP_DIR
        spec = importlib.util.spec_from_file_location(
            "_mrf_translation_build", app_dir / "translation_build.py"
        )
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load {app_dir / 'translation_build.py'}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for binary in module.compile_directory(app_dir / "i18n"):
            self.app.display_info(f"mrf-app: built {binary.name}")
