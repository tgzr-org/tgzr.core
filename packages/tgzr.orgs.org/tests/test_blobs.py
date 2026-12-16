"""The local blob store: write, read, delete (V3-D76)."""

from tgzr.orgs.org.blobs import LocalBlobStore


def test_delete_removes_blob_and_metadata(tmp_path):
    store = LocalBlobStore(tmp_path, max_bytes=1024)
    w = store.begin()
    w.write(b"hello")
    ref = w.commit("text/plain")
    found = store.open(ref.sha256)
    assert found is not None
    found[0].close()
    assert store.delete(ref.sha256) is True
    assert store.open(ref.sha256) is None
    assert not list(tmp_path.rglob(f"{ref.sha256}*"))
    assert store.delete(ref.sha256) is False
    assert store.delete("not-a-sha") is False
