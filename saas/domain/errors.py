"""Domain errors. Each one names the thing that made the rule fail."""


class DomainError(Exception):
    """Base class so callers can catch every business-rule failure at once."""


class EmptyCatalogError(DomainError):
    pass


class DuplicatePlanNameError(DomainError):
    pass


class DuplicatePlanAppError(DomainError):
    pass


class ReservedPlanNameError(DomainError):
    """The name is kept for tenants whose contents come from a package, so no plan may carry it."""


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


class InvalidBundleError(DomainError):
    """A feature bundle has an id, a title or a listed name that is not in the allowed form."""


class DuplicateBundleError(DomainError):
    pass


class UnknownBundleError(DomainError):
    pass


class BundleRequirementCycleError(DomainError):
    pass


class RequiredBundleMissingError(DomainError):
    """A bundle catalog has no bundle that every package carries. The Agent platform is sold with every package."""


class InvalidPackageSpecError(DomainError):
    """The description of a customer package is not in the allowed form."""


class InvalidCustomModuleError(InvalidPackageSpecError):
    """A customer module is not named customer_<tenant id>_<name>."""


class RequiredBundleNotIncludedError(DomainError):
    """A package leaves out a bundle that every package carries."""


class BundleRequirementNotIncludedError(DomainError):
    """A package lists a bundle without a bundle that one requires."""


class UndeclaredWorkflowError(DomainError):
    """A package lists a workflow that none of its bundles offers."""


class UndeclaredConnectorError(DomainError):
    """A package lists a connector that none of its bundles offers."""


class InvalidRetentionPolicyError(DomainError, ValueError):
    """A backup retention policy needs whole numbers: at least one record to keep, and days of zero or more."""


class InvalidMonitorThresholdError(DomainError, ValueError):
    """A monitor threshold is outside the range in which an alert can mean anything."""


class InvalidCellError(DomainError):
    """A cell has a name or a setting no cell may have."""


class UnknownCellError(DomainError):
    """No cell of this name is in the catalog."""


class CellMismatchError(DomainError):
    """A package names a cell other than the one the customer environment is being made in."""


class CellRefusesCustomModulesError(DomainError):
    """A package has modules made for the customer, and the cell was not set up to carry them."""


class CellDoesNotOwnTemplatesError(DomainError):
    """The templates are copied by every cell, so only the shared cell updates them. Nothing was changed."""
