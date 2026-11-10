"""Domain errors. Each one names the thing that made the rule fail."""


class DomainError(Exception):
    """Base class so callers can catch every business-rule failure at once."""


class EmptyCatalogError(DomainError):
    pass


class DuplicatePlanNameError(DomainError):
    pass


class DuplicatePlanAppError(DomainError):
    pass


class UnknownPlanError(DomainError):
    pass


class UnknownModuleError(DomainError):
    pass


class ModuleNotInstallableError(DomainError):
    pass


class DependencyCycleError(DomainError):
    pass


class InvalidTenantIdError(DomainError):
    pass


class InvalidTenantStateError(DomainError):
    """The tenant is in a status that does not allow the requested change."""


class InvalidServiceRoleError(DomainError):
    pass


class InvalidLeaseError(DomainError):
    pass


class LeaseLostError(DomainError):
    """The worker no longer owns the lease (expired, taken over, or the tenant is out of service). It must stop."""


class InvalidModelPriceError(DomainError):
    pass


class InvalidModelBudgetError(DomainError, ValueError):
    pass


class InvalidUsagePeriodError(DomainError, ValueError):
    pass


class InvalidCallTransitionError(DomainError):
    """A model call was settled or marked unknown when its status does not allow that."""


class InvalidToolPackError(DomainError):
    """A tool pack id or a required module name is not in the allowed form."""


class DuplicateToolPackError(DomainError):
    pass


class DuplicatePlanToolPackError(DomainError):
    pass


class UnknownToolPackError(DomainError):
    pass


class ToolPackModulesMissingError(DomainError):
    """A plan lists a tool pack whose required Odoo modules the plan does not install."""


class InvalidRetentionPolicyError(DomainError, ValueError):
    """A backup retention policy needs whole numbers: at least one record to keep, and days of zero or more."""


class InvalidMonitorThresholdError(DomainError, ValueError):
    """A monitor threshold is outside the range in which an alert can mean anything."""
