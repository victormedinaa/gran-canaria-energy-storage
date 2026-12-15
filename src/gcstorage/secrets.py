"""Secret values that never reach logs, reprs or exception messages."""

import os
from dataclasses import dataclass, field

from gcstorage.errors import MissingCredentialError

REDACTED = "***"


@dataclass(frozen=True)
class SecretToken:
    """An API token whose ``str`` and ``repr`` are redacted.

    Call :meth:`reveal` only where the value is placed into an outgoing request header.
    """

    _value: str = field(repr=False)

    def __post_init__(self) -> None:
        if not self._value:
            raise MissingCredentialError("empty token")

    def reveal(self) -> str:
        """Return the raw token."""
        return self._value

    def redact(self, text: str) -> str:
        """Return ``text`` with every occurrence of the token replaced."""
        return text.replace(self._value, REDACTED)

    def __str__(self) -> str:
        return REDACTED

    def __repr__(self) -> str:
        return f"SecretToken({REDACTED})"

    @classmethod
    def from_env(cls, variable: str) -> "SecretToken":
        """Read a token from the environment.

        Raises
        ------
        MissingCredentialError
            If the variable is unset or empty.
        """
        value = os.environ.get(variable, "").strip()
        if not value:
            raise MissingCredentialError(
                f"{variable} is not set; copy .env.example to .env and fill it, "
                f"or export {variable} in the shell"
            )
        return cls(value)
