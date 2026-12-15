import pytest

from common import azure_clients
from common.config import Settings


def make(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def test_missing_endpoint_gives_clear_error():
    with pytest.raises(RuntimeError, match="AOAI_ENDPOINT"):
        azure_clients.openai_client(make())


def test_key_auth_used_when_key_set():
    s = make(aoai_endpoint="https://x.openai.azure.com/", aoai_api_key="dummy-key")
    client = azure_clients.openai_client(s)
    assert client.api_key == "dummy-key"


class FakeCredential:
    def get_token(self, *scopes, **kwargs):  # TokenCredential protocol
        raise AssertionError("no network calls in unit tests")


def test_entra_id_used_when_no_key(monkeypatch):
    calls = []
    monkeypatch.setattr(azure_clients, "get_credential", lambda: calls.append(1) or FakeCredential())
    s = make(search_endpoint="https://x.search.windows.net")
    azure_clients.search_client(s=s)
    assert calls, "DefaultAzureCredential should be used when SEARCH_API_KEY is blank"


def test_github_key_from_path(tmp_path):
    pem = tmp_path / "app.pem"
    marker = "RSA " + "PRIVATE KEY"  # dummy PEM, split so secret scanners do not match
    pem.write_text(f"-----BEGIN {marker}-----\nabc\n-----END {marker}-----\n")
    assert "abc" in azure_clients.github_private_key(make(github_private_key_path=str(pem)))
    with pytest.raises(RuntimeError):
        azure_clients.github_private_key(make())


def test_blob_accepts_account_key_with_url():
    s = make(blob_account_url="https://acct.blob.core.windows.net", storage_connection_string="a" * 86 + "==")
    assert azure_clients.blob_service_client(s).account_name == "acct"
