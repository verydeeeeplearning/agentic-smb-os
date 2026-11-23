from openai import RateLimitError


def budget_refused(error: Exception) -> bool:
    return isinstance(error, RateLimitError) and error.status_code == 429 and error.code == 'insufficient_quota'
