"""Errors raised by use cases. They are domain errors so callers can still catch everything at once."""

from saas.domain.errors import DomainError, InvalidTenantStateError


class TemplateNameNotAllowedError(DomainError):
    """The database name is not a plain identifier or does not start with the allowed prefix."""


class DatabaseAlreadyExistsError(DomainError):
    """A build never reuses or replaces an existing database."""


class TemplateVerificationError(DomainError):
    """The finished template does not match the plan."""


class TemplateNotFoundError(DomainError):
    """No template database can be copied for the package: each one is missing or holds a module the package lacks."""


class ExternalSystemError(Exception):
    """An adapter could not use the system behind its port (database, Odoo process). The original error is the __cause__.

    It is not a business-rule failure, so it is not a DomainError; callers decide whether to retry."""


class DatabaseOperationError(ExternalSystemError):
    pass


class OdooCommandError(ExternalSystemError):
    """An Odoo process failed, timed out, or did not return what the caller needs. Details are in the log file it names."""


class TenantNotFoundError(DomainError):
    pass


class FeatureRequestNotFoundError(DomainError):
    pass


class TenantAlreadyExistsError(DomainError):
    """The tenant id is taken by a tenant that has not failed. Ids of deleted tenants are never reused."""


class IdempotencyConflictError(DomainError):
    """A request key that was used before now comes with different content."""


class TenantModulesMismatchError(DomainError):
    """The modules installed in a tenant database do not match what its plan requires."""


class DeletionNotAllowedError(InvalidTenantStateError):
    """Only a suspended tenant (or one already being deleted) may be deleted."""


class ConfirmationMismatchError(DomainError):
    """The confirmation value is not the tenant id."""


class BackupRequiredError(DomainError):
    """Deletion needs a backup taken at or after the suspension."""


class LeaseUnavailableError(DomainError):
    """Another worker holds an active lease for this tenant and workload."""


class MissingSecretError(DomainError):
    """A secret the assignment needs is not in the secret store."""


class SecretStoreError(ExternalSystemError):
    """The secret store cannot be used: its key is missing or wrong, or a stored value was changed or moved. A value that
    is simply not stored is not this error. The message never holds a value or a key."""


class UnknownProviderError(DomainError):
    """No installed Odoo module registers this provider."""


class ConnectorRefusedError(DomainError):
    """The customer database refused the connection. `code` is the reason it gave; nothing was changed there."""

    def __init__(self, code: str):
        super().__init__(f'the customer database refused the connection: {code}')
        self.code = code


class CustomModuleUnreadableError(DomainError):
    """The folder given as a customer module is not one the rules can be applied to: no folder, no readable manifest."""


class ReplenishmentRefusedError(DomainError):
    """A replenishment registration was refused, by the control plane or by the customer database. `code` is the reason;
    the customer database holds nothing of the registration then."""

    def __init__(self, code: str):
        super().__init__(f'the replenishment registration was refused: {code}')
        self.code = code


class TrialRunRefusedError(DomainError):
    """A trial run was refused, by the control plane or by the customer database. `code` is the reason; no run was made."""

    def __init__(self, code: str):
        super().__init__(f'the trial run was refused: {code}')
        self.code = code


class GatewayAccountExistsError(DomainError):
    pass


class GatewayAccountNotFoundError(DomainError):
    pass


class GatewayAuthenticationError(DomainError):
    """The gateway token is missing or unknown."""


class GatewayAccountInactiveError(DomainError):
    """The tenant is suspended at the gateway."""


class ModelNotPricedError(DomainError):
    """The requested model has no price, so its cost cannot be bounded."""


class ModelBudgetExceededError(DomainError):
    """The call would take the tenant over its monthly budget."""


class InvalidModelRequestError(DomainError):
    pass


class ProviderUnavailableError(ExternalSystemError):
    """The model provider did not answer."""


class RuntimeStoreExistsError(DomainError):
    pass


class CallNotFoundError(DomainError):
    pass


class BackupNotFoundError(DomainError):
    """No backup of the tenant matches the request."""


class UnsupportedBackupKindError(DomainError):
    """The control plane has no adapter for this kind of backup."""


class RestoreTargetExistsError(DomainError):
    """A restore never overwrites a database."""


class RestoreVerificationError(DomainError):
    """The restored database does not equal what was backed up. The restored copy has been removed."""

    def __init__(self, message: str, differences: tuple[str, ...] = ()):
        super().__init__(message)
        self.differences = tuple(differences)


class BackupRestoreError(ExternalSystemError):
    """A backup could not be written, read or restored, or it does not match its manifest. The adapter removed what it had created."""


class PackageChangeFailedError(ExternalSystemError):
    """Installing the modules of a new package revision failed. The message says whether the database was restored from
    the backup taken just before. The tenant stays out of service until an operator resumes it."""


class AcceptanceNotApplicableError(DomainError):
    """Acceptance checks belong to a package revision that is applied and on record. A tenant on a plan has none."""


class PackageRevisionConflictError(DomainError):
    """A package revision that is already stored now comes with different content. A stored revision never changes."""


class PackageRevisionOrderError(DomainError):
    """A package revision must be the one after the latest stored revision; the first one is 1."""


class TenantInOtherCellError(DomainError):
    """The customer exists, in a cell other than the one this command runs in. Nothing was changed."""

    def __init__(self, tenant_id: str, cell: str, this_cell: str):
        super().__init__(f'tenant {tenant_id} is in cell {cell}, and this command runs in cell {this_cell}: run it with --cell {cell}')
        self.tenant_id, self.cell, self.this_cell = tenant_id, cell, this_cell
