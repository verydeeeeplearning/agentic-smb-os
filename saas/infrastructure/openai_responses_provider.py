"""ModelProviderPort for an OpenAI-compatible Responses API, and the reader of the file that holds its key.

Only this process ever holds the provider key. The adapter does not follow redirects (a redirect could carry the key to
another host), accepts plain HTTP only for this machine, and reports a failed call without any text that could contain the key."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from saas.application.dtos import ProviderReply
from saas.application.errors import MissingSecretError, ProviderUnavailableError
from saas.domain.secret import Secret

_LOCAL_HOSTS = ('127.0.0.1', 'localhost', '::1')
_MAX_BODY_BYTES = 8 * 1024 * 1024
_KEY_NAME = 'OPENAI_API_KEY'


def read_api_key(path: Path, name: str = _KEY_NAME) -> Secret:
    """The value of `name` in a dotenv-style file. Raises MissingSecretError without quoting anything from the file."""
    try:
        lines = Path(path).read_text(encoding='utf-8-sig').splitlines()
    except OSError:
        raise MissingSecretError('the model key file cannot be read') from None
    for line in lines:
        key, separator, value = line.partition('=')
        value = value.strip().strip('"').strip("'")
        if separator and key.strip() == name and value:
            return Secret(value)
    raise MissingSecretError(f'the model key file has no {name}')


class OpenAiResponsesProvider:
    def __init__(self, *, base_url: str, key: Secret, timeout: tuple[float, float] = (5, 120)):
        parts = urlsplit(base_url)
        local = parts.scheme == 'http' and parts.hostname in _LOCAL_HOSTS
        if (parts.scheme != 'https' and not local) or not parts.hostname or parts.username or parts.password:
            raise ValueError('the model provider needs an https address without credentials (http only on this machine)')
        self._url, self._key, self._timeout = base_url.rstrip('/') + '/responses', key, timeout
        self._session = requests.Session()

    def respond(self, payload: Mapping[str, Any]) -> ProviderReply:
        try:
            with self._session.post(self._url, json=payload, headers={'Authorization': f'Bearer {self._key.reveal()}'},
                                    timeout=self._timeout, allow_redirects=False, stream=True) as response:
                chunks, size = [], 0
                for chunk in response.iter_content(65536):
                    size += len(chunk)
                    if size > _MAX_BODY_BYTES:
                        raise ProviderUnavailableError('the model provider answer is too large')
                    chunks.append(chunk)
                status, raw = response.status_code, b''.join(chunks)
        except requests.RequestException as error:
            raise ProviderUnavailableError(f'the model provider could not be reached ({type(error).__name__})') from None
        try:
            body = json.loads(raw)
        except ValueError:
            raise ProviderUnavailableError(f'the model provider answered HTTP {status} without JSON') from None
        if not isinstance(body, dict):
            raise ProviderUnavailableError(f'the model provider answered HTTP {status} without a JSON object')
        return ProviderReply(status, body)
