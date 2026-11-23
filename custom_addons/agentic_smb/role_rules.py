"""Permission and group rules for assigning Store OS job functions."""

OWNER = 'R1'
ROLE_ADMIN = 'R13'
PROTECTED_CODES = frozenset({OWNER, ROLE_ADMIN})
FORBIDDEN_GROUPS = frozenset({'base.group_system', 'base.group_erp_manager'})
MANAGED_BASE_GROUPS = frozenset({
    'agentic_smb.group_smb_user', 'agentic_smb.group_smb_manager', 'agentic_smb_replenishment.group_replenishment_manager',
})
SCOPES = ('company', 'sites')


def adjusted_groups(existing, desired, managed):
    return (existing - managed) | desired


def check_actor(*, manages_roles, is_owner, codes):
    if not manages_roles:
        return 'role_admin_required'
    if PROTECTED_CODES & set(codes) and not is_owner:
        return 'owner_role_required'
    return None


def check_assignment(*, login, internal, scope):
    if login.startswith('svc_') or not internal:
        return 'role_requires_internal_person'
    if scope not in SCOPES:
        return 'role_scope_unsupported'
    return None


def existing_function(*, replenishment_manager, store_manager):
    if replenishment_manager:
        return OWNER
    return 'R2' if store_manager else None
