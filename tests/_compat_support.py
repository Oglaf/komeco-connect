"""Load individual integration modules without credentials or a running HA instance."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import ModuleType
from unittest.mock import patch


PACKAGE_DIR = Path(__file__).parents[1] / "custom_components" / "komeco_connect"


def module(name: str, **attributes) -> ModuleType:
    """Make a minimal dependency double for an isolated module import."""
    result = ModuleType(name)
    result.__dict__.update(attributes)
    return result


def load_integration_module(name: str, dependencies: dict[str, ModuleType]):
    """Avoid importing integration setup or leaving dependency doubles installed."""
    package_name = "_komeco_compat_tests"
    package = module(package_name)
    package.__path__ = [str(PACKAGE_DIR)]
    spec = spec_from_file_location(f"{package_name}.{name}", PACKAGE_DIR / f"{name}.py")
    assert spec and spec.loader
    result = module_from_spec(spec)
    with patch.dict(sys.modules, {package_name: package, **dependencies}):
        spec.loader.exec_module(result)
    return result
