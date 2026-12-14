import logging
import os
import re
import string
from random import choice

_JWT_RE = re.compile(r"eyJ[\w-]*\.[\w-]*\.[\w-]+")
_ACCESS_TOKEN_RE = re.compile(r"(access_token=[^&\s\"']{6})[^&\s\"']+")


def redact_tokens(text: str) -> str:
    """
    Shorten JWTs to their last 6 characters (the first part of every JWT is the same)
    and access_token query values to their first 6, so log lines can still be matched
    to a token when debugging.
    """
    text = _JWT_RE.sub(lambda m: f"<JWT ...{m.group()[-6:]}>", text)
    return _ACCESS_TOKEN_RE.sub(r"\1...", text)


def install_log_token_redaction():
    # A record factory covers every logger and handler in the process, including the
    # ones Celery installs in workers, so tokens in task results don't reach the logs
    default_factory = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = default_factory(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:
            return record
        if "eyJ" in message or "access_token=" in message:
            record.msg, record.args = redact_tokens(message), ()
        return record

    logging.setLogRecordFactory(factory)


def _generate_secret_key(length=64):
    return ''.join(
        [choice(string.ascii_letters + string.digits) for _ in range(length)]
    )


def _generate_secret_key_file(filepath=None):
    if filepath is None:
        filepath = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        filepath = os.path.join(filepath, '.secret_key')

    secret_key = _generate_secret_key()
    with open(os.open(filepath, os.O_CREAT | os.O_WRONLY, 0o600), 'w') as f:
        f.write(secret_key)

    return secret_key


def get_secret_key(filepath=None):
    """
    We will always get a secret key, one way or another. Either find
    a cached key, generate a cached key, or just generate a non-cached key,
    sessions be damned.

    :param filepath:
    :type filepath:
    :return:
    :rtype:
    """
    if filepath is None:
        filepath = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        filepath = os.path.join(filepath, '.secret_key')

    secret_key = _generate_secret_key()
    if os.path.exists(filepath):
        with open(filepath, 'r') as f:
            secret_key = f.read()
    else:
        try:
            secret_key = _generate_secret_key_file(filepath)
        except (OSError, IOError):
            pass

    return secret_key
