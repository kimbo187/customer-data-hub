import pytest
from botocore.exceptions import ClientError

from hub.storage import AlreadyStored, S3Store

moto = pytest.importorskip("moto")


def test_s3_store(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        store = S3Store("raw")
        store.create_bucket()
        store.create_bucket()  # running the setup twice is fine
        store.put("web/1", b"data")
        assert store.get("web/1") == b"data"
        with pytest.raises(AlreadyStored):
            store.put("web/1", b"other")
        store.delete("web/1")
        with pytest.raises(ClientError):
            store.get("web/1")
