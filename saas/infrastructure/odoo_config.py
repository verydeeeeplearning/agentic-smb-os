"""Reads the module path out of an Odoo configuration file. The path is what tells the control plane which modules a cell has."""

import configparser
from pathlib import Path

from saas.domain.errors import InvalidCellError


def addons_path_of(config: Path, root: Path) -> tuple[Path, ...]:
    """The folders of `addons_path`, in the order the file names them (Odoo takes the first folder that holds a module).
    A relative folder is taken from the root of the deployment, where the Odoo processes of the control plane are started."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(Path(config).read_text(encoding='utf-8'))
        value = parser.get('options', 'addons_path')
    except (OSError, configparser.Error) as error:
        raise InvalidCellError(f'the Odoo configuration {Path(config).name} has no readable [options] addons_path') from error
    names = [name for name in map(str.strip, value.split(',')) if name]
    if not names:
        raise InvalidCellError(f'the addons_path of the Odoo configuration {Path(config).name} names no folder')
    return tuple(Path(root) / name for name in names)  # joining an absolute folder gives that folder
