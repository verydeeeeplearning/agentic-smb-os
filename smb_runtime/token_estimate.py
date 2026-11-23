import math
from functools import lru_cache


@lru_cache(maxsize=1)
def _encoding():
    try:
        import tiktoken

        return tiktoken.get_encoding('o200k_base')
    except (ImportError, OSError, ValueError):
        return None


def estimate_tokens(text, messages):
    encoding = _encoding()
    if encoding is None:
        return len(text.encode('utf-8'))
    return math.ceil(len(encoding.encode_ordinary(text)) * 1.1) + messages * 8
