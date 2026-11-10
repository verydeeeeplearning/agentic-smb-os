"""Turns PostgreSQL driver errors into the application's DatabaseOperationError at the edge of an adapter."""

import contextlib
import functools
import types

import psycopg

from saas.application.errors import DatabaseOperationError


def _translated(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except psycopg.Error as error:
            # Only the first line: the DETAIL part of a driver message can quote row contents.
            first_line = (str(error).splitlines() or [''])[0]
            raise DatabaseOperationError(f'{function.__qualname__}: {type(error).__name__}: {first_line}') from error
    return wrapper


def translate_database_errors(cls):
    """Class decorator: every public method raises DatabaseOperationError instead of a psycopg error."""
    for name, member in list(vars(cls).items()):
        if not name.startswith('_') and isinstance(member, types.FunctionType):
            setattr(cls, name, _translated(member))
    return cls


@contextlib.contextmanager
def translated_errors(label: str):
    """The same translation for a block of code, for the places a decorator cannot reach (the inside of a context manager)."""
    try:
        yield
    except psycopg.Error as error:
        first_line = (str(error).splitlines() or [''])[0]
        raise DatabaseOperationError(f'{label}: {type(error).__name__}: {first_line}') from error
