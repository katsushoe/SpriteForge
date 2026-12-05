import httpx
import pytest

from spriteforge_mcp import updater


def mock_client(monkeypatch, handler):
    client_type = httpx.Client
    monkeypatch.setattr(
        updater.httpx,
        "Client",
        lambda **kwargs: client_type(
            transport=httpx.MockTransport(handler),
            **kwargs,
        ),
    )


def test_stable_channel_filters_prereleases_and_uses_official_repository(monkeypatch):
    def response(request):
        assert str(request.url).startswith(updater.RELEASES_API)
        return httpx.Response(
            200,
            json=[
                {"tag_name": "9.0.0-rc1", "prerelease": True, "assets": []},
                {"tag_name": "0.0.1", "assets": []},
            ],
        )

    mock_client(monkeypatch, response)
    assert updater.check_updates()["version"] == "0.0.1"
    assert updater.check_updates(prereleases=True)["version"] == "9.0.0-rc1"


@pytest.mark.parametrize("code", [403, 429, 500])
def test_update_network_error_does_not_install_or_mutate_files(monkeypatch, tmp_path, code):
    mock_client(monkeypatch, lambda request: httpx.Response(code))
    before = list(tmp_path.iterdir())
    with pytest.raises(httpx.HTTPStatusError):
        updater.check_updates()
    assert list(tmp_path.iterdir()) == before


def test_update_metadata_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(updater, "METADATA_LIMIT", 10)
    mock_client(monkeypatch, lambda request: httpx.Response(200, content=b"x" * 11))
    with pytest.raises(ValueError, match="size limit"):
        updater.check_updates()


def test_update_redirect_is_not_followed(monkeypatch):
    requests = []

    def response(request):
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://example.org/untrusted"})

    mock_client(monkeypatch, response)
    with pytest.raises(httpx.HTTPStatusError):
        updater.check_updates()
    assert len(requests) == 1


# --- verified download (staging) -------------------------------------------------------

TAG = "9.9.9"
NAME = updater.package_name(TAG)
BASE = f"{updater.REPOSITORY}/releases/download/{TAG}/"
STORAGE = "https://release-assets.githubusercontent.com/blob"
PACKAGE = b"MSI" * 1000


def release(assets=(NAME, updater.MANIFEST_NAME)):
    return {
        "tag_name": TAG,
        "assets": [{"name": n, "browser_download_url": BASE + n} for n in assets],
    }


def serve(monkeypatch, *, manifest=None, package=PACKAGE, redirect=STORAGE, rel=None):
    import hashlib

    digest = hashlib.sha256(PACKAGE).hexdigest()
    manifest = manifest if manifest is not None else f"{digest}  {NAME}\n".encode()
    seen = []
    monkeypatch.setattr(updater.platform, "system", lambda: "Windows")
    monkeypatch.setattr(updater.platform, "machine", lambda: "AMD64")

    def handler(request):
        url = str(request.url)
        seen.append(url)
        if url.startswith(updater.RELEASES_API):
            return httpx.Response(200, json=[rel or release()])
        if url == BASE + NAME:
            return httpx.Response(302, headers={"Location": redirect})
        if url == STORAGE:
            return httpx.Response(200, content=package)
        if url == BASE + updater.MANIFEST_NAME:
            return httpx.Response(200, content=manifest)
        return httpx.Response(404)

    mock_client(monkeypatch, handler)
    return seen


@pytest.fixture
def paths(tmp_path):
    from spriteforge_mcp.config import Paths

    return Paths(tmp_path / "data")


def staged_files(paths):
    folder = updater.updates_dir(paths)
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_download_verifies_and_stages_the_package(monkeypatch, paths):
    serve(monkeypatch)
    result = updater.download_update(paths)
    assert result["state"] == "staged" and result["version"] == TAG
    assert result["apply_available"] is False
    assert staged_files(paths) == [NAME, "staged.json"]
    status = updater.staged_status(paths)
    assert status["state"] == "staged" and status["size"] == len(PACKAGE)


def test_status_detects_a_changed_package(monkeypatch, paths):
    serve(monkeypatch)
    updater.download_update(paths)
    (updater.updates_dir(paths) / NAME).write_bytes(b"tampered")
    assert updater.staged_status(paths)["state"] == "invalid"


def test_status_without_download(paths):
    assert updater.staged_status(paths) == {"state": "not_staged", "apply_available": False}


def test_hash_mismatch_stages_nothing(monkeypatch, paths):
    serve(monkeypatch, package=b"other bytes")
    with pytest.raises(updater.UpdateError, match="SHA-256"):
        updater.download_update(paths)
    assert staged_files(paths) == []


@pytest.mark.parametrize(
    "target",
    ["https://example.org/evil.msi", "http://objects.githubusercontent.com/blob"],
)
def test_redirect_outside_github_storage_is_refused(monkeypatch, paths, target):
    seen = serve(monkeypatch, redirect=target)
    with pytest.raises(updater.UpdateError, match="untrusted"):
        updater.download_update(paths)
    assert target not in seen
    assert staged_files(paths) == []


def test_package_size_limit(monkeypatch, paths):
    monkeypatch.setattr(updater, "PACKAGE_LIMIT", 10)
    serve(monkeypatch)
    with pytest.raises(updater.UpdateError, match="size limit"):
        updater.download_update(paths)
    assert staged_files(paths) == []


@pytest.mark.parametrize(
    "manifest",
    [b"", b"not a manifest line\n", ("0" * 64 + "  other.msi\n").encode()],
)
def test_manifest_without_the_package_hash_is_refused(monkeypatch, paths, manifest):
    serve(monkeypatch, manifest=manifest)
    with pytest.raises(updater.UpdateError, match="SHA256SUMS"):
        updater.download_update(paths)
    assert staged_files(paths) == []


def test_release_without_manifest_is_not_downloaded(monkeypatch, paths):
    seen = serve(monkeypatch, rel=release(assets=(NAME,)))
    result = updater.download_update(paths)
    assert result["state"] == "unverified_package"
    assert all(not url.startswith(BASE) for url in seen)


def test_unofficial_asset_url_is_not_downloaded(monkeypatch, paths):
    rel = release()
    rel["assets"][0]["browser_download_url"] = "https://example.org/" + NAME
    serve(monkeypatch, rel=rel)
    result = updater.download_update(paths)
    assert result["state"] == "metadata_only"
    assert staged_files(paths) == []


def test_old_release_is_not_downloaded(monkeypatch, paths):
    rel = release()
    rel["tag_name"] = "0.0.0"
    serve(monkeypatch, rel=rel)
    assert updater.download_update(paths)["state"] == "up_to_date"


def test_tray_download_item_follows_check_result(monkeypatch, paths):
    from spriteforge_mcp.config import Settings
    from spriteforge_mcp.tray import TrayController

    controller = TrayController(paths, Settings(), language="en")
    item = next(i for i in controller.updates_menu().items if i.text == "Download update")
    assert not item.enabled
    serve(monkeypatch)
    controller.check_update()
    assert item.enabled
    controller.download()
    assert not item.enabled
    assert controller.update["message"].startswith(f"Update {TAG} was downloaded and verified")
    assert updater.staged_status(paths)["state"] == "staged"
    controller.executor.shutdown()
