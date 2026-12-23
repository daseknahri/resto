"""Keep SignupPhoneClaim current when an owner edits their Profile.

The claim table is the signup phone-uniqueness authority (see
sales.models.SignupPhoneClaim). Backfill covers numbers present at
migration time; this signal claims a number an owner later puts on
their profile (whatsapp or phone) so a subsequent self-signup with
that number is refused atomically instead of squatting it. It never
blocks the profile save itself: if another tenant already holds the
claim, the edit stands and the first claim keeps priority.
"""
import logging

from django.db import IntegrityError, transaction
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver
from django_tenants.utils import get_public_schema_name, schema_context

logger = logging.getLogger(__name__)


@receiver(post_save, sender="tenancy.Profile", dispatch_uid="sales_claim_profile_phone")
def claim_profile_phone(sender, instance, update_fields=None, **kwargs):
    if kwargs.get("raw"):
        return
    if update_fields is not None and not ({"whatsapp", "phone"} & set(update_fields)):
        return
    from accounts.phone import normalize_e164

    numbers = []
    for raw in (getattr(instance, "whatsapp", ""), getattr(instance, "phone", "")):
        phone = normalize_e164(raw or "", "212")
        if phone and phone not in numbers:
            numbers.append(phone)
    if not getattr(instance, "tenant_id", None):
        return
    from .models import SignupPhoneClaim

    try:
        with schema_context(get_public_schema_name()):
            # Release this tenant's PROFILE-sourced claims for numbers
            # no longer on the profile (21 Dec next2 A): without this,
            # typing any WhatsApp number into a profile squatted it
            # forever -- the victim could never sign up, even after the
            # number was removed. Self-signup claims are NOT released
            # here (anti trial-abuse: the signup number stays claimed).
            SignupPhoneClaim.objects.filter(
                tenant_id=instance.tenant_id, source="profile"
            ).exclude(phone_e164__in=numbers).delete()
            for phone in numbers:
                try:
                    with transaction.atomic():
                        SignupPhoneClaim.objects.get_or_create(
                            phone_e164=phone,
                            defaults={
                                "tenant_id": instance.tenant_id,
                                "source": "profile",
                            },
                        )
                except IntegrityError:
                    # Lost a concurrent claim race; the unique row is
                    # the authority and already exists.
                    pass
    except Exception:
        # Best-effort: a claim-sync failure must never break saving a
        # restaurant profile. Logged, not silent.
        logger.exception(
            "signup phone claim sync failed tenant_id=%s", instance.tenant_id
        )


@receiver(pre_delete, sender="tenancy.Tenant",
          dispatch_uid="sales_release_claims_on_tenant_delete")
def release_claims_on_tenant_delete(sender, instance, **kwargs):
    """Next17 A carried (claim rows for deleted tenants): the claim
    FK is SET_NULL, so a deleted tenant left a tenant-null claim
    blocking the number until the 1h stale window from claim
    creation. Deleting the tenant releases its claims outright --
    pre_delete, while they still point at it. Best-effort like the
    profile sync: never block the tenant delete itself."""
    if not getattr(instance, "pk", None):
        return
    from .models import SignupPhoneClaim

    try:
        with schema_context(get_public_schema_name()):
            SignupPhoneClaim.objects.filter(
                tenant_id=instance.pk).delete()
    except Exception:
        logger.exception(
            "signup phone claim release failed tenant_id=%s",
            instance.pk)
