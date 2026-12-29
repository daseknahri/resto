"""Flawfix 2026-12-29: local media URLs must not be upgraded to https.

The http->https upgrade for same-host /media/ URLs broke every dish
photo on local dev stacks (http-only backend, *.localhost tenants):
the browser requested https://...:8000/media/... and the image
fallback hid the photo. Production hosts keep the upgrade.
"""
from types import SimpleNamespace

from menu.serializers import _normalize_local_media_url as menu_norm
from tenancy.serializers import _normalize_local_media_url as tenancy_norm


def _req(host, secure=False):
    return SimpleNamespace(
        get_host=lambda: host,
        is_secure=lambda: secure,
        META={"HTTP_HOST": host},
    )


def test_localhost_media_stays_http():
    for norm in (menu_norm, tenancy_norm):
        url = "http://menu-only-demo.localhost:8000/media/lanea-test/x.jpg"
        assert norm(url, _req("menu-only-demo.localhost:8000")) == url
        url2 = "http://127.0.0.1:8000/media/x.jpg"
        assert norm(url2, _req("127.0.0.1:8000")) == url2
        url3 = "http://localhost:8000/media/x.jpg"
        assert norm(url3, _req("localhost:8000")) == url3


def test_production_media_still_upgrades_to_https():
    for norm in (menu_norm, tenancy_norm):
        out = norm(
            "http://demo.example.com/media/x.jpg?v=1",
            _req("demo.example.com"),
        )
        assert out == "https://demo.example.com/media/x.jpg?v=1"


def test_relative_media_unchanged_shape():
    for norm in (menu_norm, tenancy_norm):
        assert norm("/media/x.jpg", _req("demo.localhost:8000")) == (
            "http://demo.localhost:8000/media/x.jpg"
        )
        assert norm("", _req("demo.example.com")) == ""
