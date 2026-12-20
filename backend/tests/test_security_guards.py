"""Unit tests for configuration and webhook security guards."""

import socket
import uuid
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.core.config import _DEFAULT_JWT_SECRET, Settings
from app.schemas.webhook import EndpointCreate
from app.services import webhooks as webhook_service
from app.services.exceptions import ServiceError
from app.webhooks.security import is_allowed_self_webhook_target, validate_webhook_url


def test_default_jwt_secret_allowed_in_dev_and_test():
    for env in ("development", "dev", "test", "testing", "local"):
        cfg = Settings(environment=env, jwt_secret=_DEFAULT_JWT_SECRET)
        assert cfg.jwt_secret == _DEFAULT_JWT_SECRET


@pytest.mark.parametrize("env", ["production", "prod", "staging"])
def test_default_jwt_secret_rejected_outside_dev(env: str):
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(environment=env, jwt_secret=_DEFAULT_JWT_SECRET)


def test_custom_jwt_secret_allowed_in_production():
    secret = "a" * 48
    cfg = Settings(environment="production", jwt_secret=secret)
    assert cfg.jwt_secret == secret


def test_blank_jwt_secret_rejected_in_production():
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(environment="production", jwt_secret="   ")


def test_webhook_url_accepts_public_https():
    url = "https://example.com/webhooks"
    assert validate_webhook_url(url) == url
    assert EndpointCreate(url=url).url == url


def test_webhook_url_omitted_allowed():
    assert EndpointCreate(event_types=["webhook.test"]).url is None


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.com/hook",
        "http://127.0.0.1/hook",
        "http://localhost/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://172.16.0.1/internal",
        "http://192.168.1.1/internal",
        "http://[::1]/hook",
        "http://[::ffff:127.0.0.1]/hook",
        "http://224.0.0.1/hook",
        "http://0.0.0.0/hook",
    ],
)
def test_webhook_url_rejects_unsafe_targets(bad_url: str):
    with pytest.raises(ValueError):
        validate_webhook_url(bad_url)
    with pytest.raises(ValidationError):
        EndpointCreate(url=bad_url)


def test_webhook_url_dns_resolution_rejects_private_ip():
    fake_addrinfo = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    with patch("app.webhooks.security.socket.getaddrinfo", return_value=fake_addrinfo):
        with pytest.raises(ValueError, match="private, loopback, or reserved"):
            validate_webhook_url("https://rebind.example.com/hook", resolve_dns=True)


def test_webhook_url_dns_resolution_accepts_public_ip():
    fake_addrinfo = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    with patch("app.webhooks.security.socket.getaddrinfo", return_value=fake_addrinfo):
        url = "https://example.com/hook"
        assert validate_webhook_url(url, resolve_dns=True) == url


async def test_service_create_endpoint_rejects_ssrf():
    with pytest.raises(ServiceError):
        await webhook_service.create_endpoint(
            db=None,  # type: ignore[arg-type]
            endpoint_id=uuid.uuid4(),
            owner_id=uuid.uuid4(),
            url="http://169.254.169.254/latest/meta-data/",
            event_types=["webhook.test"],
            description=None,
        )


def test_webhook_self_origins_defaults():
    dev_cfg = Settings(environment="development")
    assert "http://localhost:8000" in dev_cfg.webhook_self_origins_list
    assert "http://127.0.0.1:8000" in dev_cfg.webhook_self_origins_list

    prod_cfg = Settings(environment="production", jwt_secret="x" * 48)
    assert prod_cfg.webhook_self_origins_list == []

    prod_explicit = Settings(
        environment="production",
        jwt_secret="x" * 48,
        webhook_self_origins="https://api.example.com",
    )
    assert prod_explicit.webhook_self_origins_list == ["https://api.example.com"]


@pytest.mark.parametrize(
    "self_url",
    [
        "http://localhost:8000/api/v1/webhooks/inbox/123e4567-e89b-12d3-a456-426614174000",
        "http://127.0.0.1:8000/api/v1/webhooks/inbox/123e4567-e89b-12d3-a456-426614174000",
        "http://localhost:8000/api/v1/webhooks/sink/fail",
        "http://127.0.0.1:8000/api/v1/webhooks/sink/fail",
    ],
)
def test_self_webhook_targets_allowed(self_url: str):
    assert is_allowed_self_webhook_target(self_url) is True
    assert validate_webhook_url(self_url, resolve_dns=True, allow_self_targets=True) == self_url
    assert EndpointCreate(url=self_url).url == self_url


@pytest.mark.parametrize(
    "bad_self_url",
    [
        "http://localhost:8000/api/v1/auth/login",
        "http://localhost:8000/api/v1/admin",
        "http://localhost:8000/api/v1/webhooks/inbox/../admin",
        "http://localhost:8000/api/v1/webhooks/inbox/%2e%2e/admin",
        "http://localhost:8000/api/v1/webhooks/inbox/",
        "http://localhost:8000/api/v1/webhooks/inbox/abc/extra",
        "http://localhost:8000/api/v1/webhooks/sink/fail?x=1",
        "http://localhost:8000/api/v1/webhooks/sink/fail#frag",
        "http://user:pass@localhost:8000/api/v1/webhooks/sink/fail",
        "http://127.0.0.1:9999/api/v1/webhooks/sink/fail",
        "http://127.0.0.1:8000/",
        "https://localhost:8000/api/v1/webhooks/sink/fail",
        "http://169.254.169.254/api/v1/webhooks/sink/fail",
        "http://10.0.0.1:8000/api/v1/webhooks/sink/fail",
        "file:///api/v1/webhooks/sink/fail",
        "ftp://localhost:8000/api/v1/webhooks/sink/fail",
    ],
)
def test_self_webhook_allowlist_rejects_abuse(bad_self_url: str):
    assert is_allowed_self_webhook_target(bad_self_url) is False
    with pytest.raises(ValueError):
        validate_webhook_url(bad_self_url, resolve_dns=True, allow_self_targets=True)
    with pytest.raises(ValidationError):
        EndpointCreate(url=bad_self_url)
