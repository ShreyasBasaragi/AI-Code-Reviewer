"""GitHub/webhook credential storage — environment variable and in-memory mode.

macOS Keychain support removed (Windows/Linux compatible).
Credentials are read from environment variables; set() stores session-only in memory.
"""

from __future__ import annotations

import os
import threading
from typing import Optional


class CredentialStoreError(RuntimeError):
    pass


class CredentialStore:
    ENVIRONMENT = {
        "github_token": "GITHUB_TOKEN",
        "webhook_secret": "GITHUB_WEBHOOK_SECRET",
    }

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._memory: dict[str, Optional[str]] = {}

    @property
    def persistence_available(self) -> bool:
        return False

    def get(self, name: str) -> Optional[str]:
        with self._lock:
            if name in self._memory:
                return self._memory[name]
            env_name = self.ENVIRONMENT.get(name)
            return os.getenv(env_name) if env_name else None

    def set(self, name: str, value: str, *, persistent: bool = False) -> str:
        if name not in self.ENVIRONMENT or not isinstance(value, str) or not value or "\x00" in value or len(value) > 4096:
            raise CredentialStoreError("credential_value_invalid")
        if persistent:
            raise CredentialStoreError("secure_credential_store_unavailable_choose_session_only")
        with self._lock:
            self._memory[name] = value
            return "session_only_process_memory"

    def remove(self, name: str) -> str:
        if name not in self.ENVIRONMENT:
            raise CredentialStoreError("credential_name_invalid")
        with self._lock:
            env_name = self.ENVIRONMENT[name]
            if os.getenv(env_name):
                raise CredentialStoreError("credential_is_environment_managed_remove_it_from_server_environment")
            self._memory[name] = None
            return "removed"

    def status(self) -> dict[str, object]:
        def configured(name: str):
            try:
                return bool(self.get(name))
            except CredentialStoreError:
                return None
        return {
            "github_token_configured": configured("github_token"),
            "webhook_secret_configured": configured("webhook_secret"),
            "persistent_storage_available": False,
            "storage_mode": "session_only_available",
        }


CREDENTIALS = CredentialStore()
