"""Fields and response tools for the two inventory decisions."""

REPLENISHMENT_KEYS = frozenset({'action', 'quantity', 'arrival_ref', 'summary'})
PORTFOLIO_KEYS = frozenset({'lines', 'summary'})
REPLENISHMENT_TOOL = 'ReplenishmentChoice'
PORTFOLIO_TOOL = 'PortfolioChoice'
