"""Company-specific words used by the Store OS interface."""


def term(env, key):
    return env['smb.display.term']._term(key)
