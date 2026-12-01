"""Cross-account sessions: a read-only role for investigation, a fix role for the executor."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import boto3
from botocore.config import Config

from cloudops.config import Settings

_REFRESH_MARGIN = timedelta(minutes=5)
_BOTO_CONFIG = Config(retries={"mode": "adaptive", "max_attempts": 6})


class UnknownAccountError(ValueError):
    pass


def _session_name(prefix: str, suffix: str = "") -> str:
    name = prefix + (("-" + re.sub(r"[^\w+=,.@-]", "-", suffix)) if suffix else "")
    return name[:64]


class SessionFactory:
    def __init__(self, settings: Settings, base_session: boto3.Session | None = None):
        self._settings = settings
        self._base = base_session or boto3.Session()
        self._sts = self._base.client("sts")
        self._cache: dict[tuple[str, str], dict] = {}

    def _credentials(self, account_id: str, role_name: str, session_name: str, cache: bool) -> dict:
        if account_id not in set(self._settings.accounts.values()):
            raise UnknownAccountError(f"account {account_id} is not configured")
        key = (account_id, role_name)
        creds = self._cache.get(key) if cache else None
        if creds and creds["Expiration"] - _REFRESH_MARGIN > datetime.now(timezone.utc):
            return creds
        creds = self._sts.assume_role(
            RoleArn=f"arn:aws:iam::{account_id}:role/{role_name}", RoleSessionName=session_name
        )["Credentials"]
        if cache:
            self._cache[key] = creds
        return creds

    @staticmethod
    def _client(service: str, region: str, creds: dict):
        return boto3.client(
            service,
            region_name=region,
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
            config=_BOTO_CONFIG,
        )

    def read_client(self, service: str, account_id: str, region: str):
        creds = self._credentials(account_id, self._settings.read_role_name, "cloudops-read", cache=True)
        return self._client(service, region, creds)

    def fix_client(self, service: str, account_id: str, region: str, incident_sys_id: str):
        name = _session_name("cloudops-fix", incident_sys_id[:51])
        creds = self._credentials(account_id, self._settings.fix_role_name, name, cache=False)
        return self._client(service, region, creds)
