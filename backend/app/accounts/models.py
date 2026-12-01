"""Lightweight account domain models shared across storage, paths, and logging."""

from dataclasses import dataclass, field
from typing import Literal

USERNAME_PATTERN = r'^[a-zA-Z0-9_]{3,32}$'
Role = Literal['admin', 'user']


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: Role
    uses_username_directory: bool = False


@dataclass(frozen=True)
class Account:
    user: User
    password_hash: str = field(repr=False)
