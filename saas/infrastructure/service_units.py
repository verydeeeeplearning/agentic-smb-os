"""Generate definitions for the destination OS without invoking its service manager."""

import re
from pathlib import PurePosixPath, PureWindowsPath
from subprocess import list2cmdline
from xml.etree import ElementTree as ET

TOOL = 'saas.infrastructure.cli'
NAMESPACE = 'http://schemas.microsoft.com/windows/2004/02/mit/task'
GATEWAY_HOST = '127.0.0.1'
GATEWAY_PORT = '8090'


def _arguments(request, unit, root):
    runtime = {
        'schedule': ('schedule_service', 'schedules', 60),
        'monitor': ('monitor_service', 'monitor-service', 10),
        'build': ('build_service', 'build-worker', None),
    }
    if unit.run in runtime:
        module, directory, interval = runtime[unit.run]
        args = ('-m', f'smb_runtime.{module}', '--config', str(root / '.local/smb-os' / directory / f'{request.cell}.json'))
        return (*args, '--interval', str(unit.interval_seconds or interval)) if interval else args
    options = {
        'gateway': ('gateway', '--host', GATEWAY_HOST, '--port', GATEWAY_PORT,
                    '--key-file', str(root / '.local/smb-os/i3/model.env')),
        'backups': ('scheduled-backups', '--interval-hours', '24', '--verify'),
        'prune': ('prune-backups',),
        'health': ('monitor', '--gateway-url', f'http://{GATEWAY_HOST}:{GATEWAY_PORT}'),
    }
    return ('-m', TOOL, '--cell', request.cell, '--control-database', request.control_database,
            '--runtime-database', request.runtime_database, '--pg-port', str(request.pg_port), *options[unit.run])


def _quote(value, *, command=False):
    value = value.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%')
    if command:
        value = value.replace('$', '$$')
    return f'"{value}"'


def _systemd(request, unit, root, python, arguments):
    service = unit.name + '.service'
    working_directory = str(root).replace('%', '%%')
    environment_file = str(root / '.local/smb-os' / f'service-{request.cell}.env').replace('%', '%%')
    lines = [
        '[Unit]', f'Description={unit.name}', 'After=network-online.target', '',
        '[Service]', f'Type={"simple" if unit.continuous else "oneshot"}', f'User={request.run_as}',
        f'WorkingDirectory={working_directory}',
        f'EnvironmentFile=-{environment_file}',
        'ExecStart=' + ' '.join(_quote(part, command=True) for part in (str(python), *arguments)),
    ]
    if unit.continuous:
        lines.extend(('Restart=always', 'RestartSec=5s', 'KillSignal=SIGTERM', 'TimeoutStopSec=75s',
                      '', '[Install]', 'WantedBy=multi-user.target'))
    files = {service: '\n'.join(lines) + '\n'}
    if not unit.continuous:
        schedule = (f'OnCalendar=*-*-* {unit.at}:00\nPersistent=true' if unit.at else
                    f'OnActiveSec={unit.every_minutes}min\nOnUnitActiveSec={unit.every_minutes}min')
        files[unit.name + '.timer'] = (
            f'[Unit]\nDescription={unit.name}\n\n[Timer]\n{schedule}\nUnit={service}\n\n[Install]\nWantedBy=timers.target\n'
        )
    return files


def _windows(request, unit, root, python, arguments):
    task = ET.Element('Task', xmlns=NAMESPACE, version='1.3')
    triggers = ET.SubElement(task, 'Triggers')
    if unit.continuous:
        ET.SubElement(triggers, 'BootTrigger')
    elif unit.at:
        trigger = ET.SubElement(triggers, 'CalendarTrigger')
        ET.SubElement(trigger, 'StartBoundary').text = f'2000-01-01T{unit.at}:00'
        ET.SubElement(ET.SubElement(trigger, 'ScheduleByDay'), 'DaysInterval').text = '1'
    else:
        trigger = ET.SubElement(triggers, 'TimeTrigger')
        ET.SubElement(trigger, 'StartBoundary').text = '2000-01-01T00:00:00'
        repetition = ET.SubElement(trigger, 'Repetition')
        ET.SubElement(repetition, 'Interval').text = f'PT{unit.every_minutes}M'
    principal = ET.SubElement(ET.SubElement(task, 'Principals'), 'Principal', id='Operator')
    ET.SubElement(principal, 'UserId').text = request.run_as
    ET.SubElement(principal, 'LogonType').text = 'Password'
    ET.SubElement(principal, 'RunLevel').text = 'LeastPrivilege'
    settings = ET.SubElement(task, 'Settings')
    ET.SubElement(settings, 'MultipleInstancesPolicy').text = 'IgnoreNew'
    ET.SubElement(settings, 'DisallowStartIfOnBatteries').text = 'false'
    ET.SubElement(settings, 'StopIfGoingOnBatteries').text = 'false'
    if unit.continuous:
        ET.SubElement(settings, 'ExecutionTimeLimit').text = 'PT0S'
        restart = ET.SubElement(settings, 'RestartOnFailure')
        ET.SubElement(restart, 'Interval').text = 'PT1M'
        ET.SubElement(restart, 'Count').text = '3'
    else:
        ET.SubElement(settings, 'StartWhenAvailable').text = 'true'
    command = ET.SubElement(ET.SubElement(task, 'Actions', Context='Operator'), 'Exec')
    ET.SubElement(command, 'Command').text = str(python)
    ET.SubElement(command, 'Arguments').text = list2cmdline(arguments)
    ET.SubElement(command, 'WorkingDirectory').text = str(root)
    ET.indent(task)
    return {unit.name + '.xml': ET.tostring(task, encoding='unicode', xml_declaration=True) + '\n'}


class ServiceUnitWriter:
    def write(self, request, units):
        linux = request.target == 'systemd'
        path_type = PurePosixPath if linux else PureWindowsPath
        root, python = path_type(request.root), path_type(request.python)
        options = (request.root, request.python, request.run_as, request.control_database, request.runtime_database)
        if not root.is_absolute() or not python.is_absolute() or any(not value or not value.isprintable() for value in options):
            raise ValueError('supply absolute destination paths, an account and printable settings')
        if linux and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', request.run_as):
            raise ValueError('invalid systemd account name')
        render = _systemd if linux else _windows
        files = {}
        for unit in units:
            files.update(render(request, unit, root, python, _arguments(request, unit, root)))
        try:
            request.out.mkdir(parents=True, exist_ok=True)
            paths = {request.out / name: body for name, body in files.items()}
            for path in paths:
                if path.exists() or path.is_symlink():
                    raise FileExistsError(f'{path} already exists')
            for path, body in paths.items():
                with path.open('x', encoding='utf-8', newline='\n') as output:
                    output.write(body)
        except OSError as error:
            raise ValueError(f'could not write service definitions: {error}') from error
        return tuple(str(path) for path in paths)
