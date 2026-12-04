import importlib
import sys
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _install_voracity2_alias() -> None:
    if "voracity" not in sys.modules:
        root_pkg = types.ModuleType("voracity")
        root_pkg.__file__ = str(REPO_ROOT / "__init__.py")
        root_pkg.__path__ = [str(REPO_ROOT)]
        root_pkg.__package__ = "voracity"
        sys.modules["voracity"] = root_pkg

    if "voracity2" not in sys.modules:
        pkg = types.ModuleType("voracity2")
        pkg.__file__ = str(REPO_ROOT / "__init__.py")
        pkg.__path__ = [str(REPO_ROOT)]
        pkg.__package__ = "voracity2"
        sys.modules["voracity2"] = pkg

    settings = importlib.import_module("voracity2.settings")
    settings.DATABASE_URL = "sqlite:///:memory:"


_install_voracity2_alias()
