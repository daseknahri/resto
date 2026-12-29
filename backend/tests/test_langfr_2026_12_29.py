"""Langfr 2026-12-29: new tenant profiles default to French.

Signup forces fr; the model default was en, so non-signup creation
paths started English-first. Existing rows are untouched (default
only, migration 0066 has no data operation).
"""
from tenancy.models import Profile


def test_profile_language_field_default_is_fr():
    field = Profile._meta.get_field("language")
    assert field.default == "fr"


def test_unsaved_profile_instance_defaults_fr():
    assert Profile().language == "fr"


def test_explicit_language_is_kept():
    assert Profile(language="ar").language == "ar"
    assert Profile(language="en").language == "en"
