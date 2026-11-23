"""Build the existing SaaS control plane behind the runtime boundary."""

# What a settings file may choose about the control plane. Anything that could point secrets or data somewhere else is not on it.
_CONTROL_PLANE_CHOICES = ('control_database', 'pg_host', 'pg_port', 'pg_user', 'gateway_url', 'odoo_url_template', 'cell')


def control_plane_settings(assignment):
    from saas.infrastructure.composition import ControlPlaneSettings
    chosen = assignment.get('control_plane') or {}
    unknown = sorted(set(chosen) - set(_CONTROL_PLANE_CHOICES))
    if unknown:
        raise SystemExit(f'the assignment may not choose {unknown}')
    return ControlPlaneSettings(**chosen)


def _control_plane(settings):
    from saas.infrastructure.composition import ControlPlane
    return ControlPlane(control_plane_settings(settings['assignment']))
