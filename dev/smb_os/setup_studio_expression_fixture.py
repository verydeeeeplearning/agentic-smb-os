"""Reuse the guarded virtual fixture/consumption path for separate expression/nesting SKUs."""

import sys

import setup_studio_control_fixture as control

control.DIRECTORY = control.ROOT / '.local/smb-os/studio-expression'
control.EXPECTED_COMPILER_VERSION = 'native-inventory-3'
control.CASES = {kind: dict(values, name=values['name'].replace('분기·반복', '조건식·중첩 반복'))
                 for kind, values in control.CASES.items()}
provision_control = control.provision


def provision(root, base, seed):
    result = provision_control(root, base, seed)
    result.update(fixture_version='inventory-expression-v1', schema_version=5,
                  compiler_version='native-inventory-3', condition_registry_version='inventory-expressions@1',
                  directory='.local/smb-os/studio-expression')
    return result


control.provision = provision
if __name__ == '__main__':
    if '--seed' not in sys.argv:
        sys.argv.extend(['--seed', '20261107-expr-v1'])
    control.main()
