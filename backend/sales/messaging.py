from urllib.parse import quote_plus

import logging
from django.conf import settings
from django.core.mail import send_mail
from config.logging_utils import mask_email

logger = logging.getLogger("app.email")


def tenant_mail_locale(tenant) -> str:
    """Best available owner-mail language for a tenant (heavy24-F).

    Profile.language is the storefront language (signup sets "fr");
    there is no stored owner-UI locale yet, so this is the honest
    signal until one exists. Missing/unsupported -> "en" (legacy
    behaviour, never a surprise switch). Darija mail copy stays
    native-check gated: "ary" is passed through and the mailers
    fall back to French, like the ary UI catalog.
    """
    try:
        language = (getattr(getattr(tenant, "profile", None), "language", "") or "")
    except Exception:  # noqa: BLE001 - mail must never break on profile shape
        language = ""
    raw = str(language).strip().lower().split("-")[0].split("_")[0]
    return raw if raw in ("en", "fr", "ar", "ary") else "en"


def primary_domain_for_tenant(tenant) -> str:
    # Next130 A: garbage stored primary domain (or slug)
    # reads unconfigured, never the activation-link host.
    from config.brand import plain_stored_host

    primary = tenant.domains.filter(is_primary=True).first()
    host = plain_stored_host(
        getattr(primary, "domain", "") if primary else "")
    if host:
        return host
    slug = plain_stored_host(getattr(tenant, "slug", ""))
    if slug and "." not in slug:
        return f"{slug}.localhost"
    return "localhost"


def build_tenant_frontend_url(tenant) -> str:
    domain = primary_domain_for_tenant(tenant)
    if domain.endswith(".localhost") or domain == "localhost":
        return f"http://{domain}:5173"
    return f"https://{domain}"


def build_workspace_url(tenant) -> str:
    return f"{build_tenant_frontend_url(tenant)}/owner"


def build_onboarding_url(tenant) -> str:
    return f"{build_tenant_frontend_url(tenant)}/owner/onboarding"


def build_billing_url(tenant) -> str:
    # Owner billing lives as a tab on the owner profile page
    # (OwnerLayout settings menu); reminder mail must land there,
    # not on /admin (newwork23 B).
    return f"{build_tenant_frontend_url(tenant)}/owner/profile?tab=billing"


def build_signin_url(tenant) -> str:
    return f"{build_tenant_frontend_url(tenant)}/signin"


def build_public_menu_url(tenant) -> str:
    # /browse = dishes; /menu is the Infos/lead page. The link a new owner
    # shares must land scanners on food (same rule as QR/StepPublish).
    return f"{build_tenant_frontend_url(tenant)}/browse"


def build_admin_url(tenant) -> str:
    domain = primary_domain_for_tenant(tenant)
    if domain.endswith(".localhost") or domain == "localhost":
        return f"http://{domain}:8000/admin/"
    return f"https://{domain}/admin/"


def build_activation_url(tenant, token: str) -> str:
    return f"{build_tenant_frontend_url(tenant)}/activate?token={token}"


def build_reservation_manage_url(tenant, token) -> str:
    """Public self-service link a customer uses to view/cancel their own booking."""
    return f"{build_tenant_frontend_url(tenant)}/r/{token}"


def send_reservation_confirmation_email(tenant, lead, manage_url: str) -> int:
    """Email the customer their booking details + a self-service cancel link. Best-effort."""
    email = (getattr(lead, "email", "") or "").strip()
    if not email:
        return 0
    when = ""
    try:
        if lead.booked_for:
            when = lead.booked_for.strftime("%A %d %B %Y at %H:%M")
    except Exception:  # noqa: BLE001
        when = ""
    name = (getattr(lead, "name", "") or "").strip() or "there"
    tenant_name = getattr(tenant, "name", "") or "the restaurant"
    body = (
        f"Hello {name},\n\n"
        f"We've received your reservation at {tenant_name}.\n"
    )
    if when:
        body += f"When: {when}\n"
    if getattr(lead, "party_size", None):
        body += f"Party size: {lead.party_size}\n"
    body += (
        "\nNeed to cancel or check your booking? Use this link:\n"
        f"{manage_url}\n\n"
        "We look forward to seeing you.\n"
    )
    sent = send_mail(
        f"Your reservation at {tenant_name}",
        body,
        None,
        [email],
        fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True),
    )
    if sent < 1:
        logger.warning("Reservation confirmation email not sent", extra={"target_email": mask_email(email)})
    return sent


def send_reservation_confirmed_email(tenant, lead, manage_url: str) -> int:
    """Email the customer that their reservation has been confirmed by the restaurant. Best-effort."""
    email = (getattr(lead, "email", "") or "").strip()
    if not email:
        return 0
    when = ""
    try:
        if lead.booked_for:
            when = lead.booked_for.strftime("%A %d %B %Y at %H:%M")
    except Exception:  # noqa: BLE001
        when = ""
    name = (getattr(lead, "name", "") or "").strip() or "there"
    tenant_name = getattr(tenant, "name", "") or "the restaurant"
    body = (
        f"Hello {name},\n\n"
        f"Great news — {tenant_name} has confirmed your reservation!\n"
    )
    if when:
        body += f"When: {when}\n"
    if getattr(lead, "party_size", None):
        body += f"Party size: {lead.party_size}\n"
    body += (
        "\nNeed to cancel or manage your booking? Use this link:\n"
        f"{manage_url}\n\n"
        "We look forward to seeing you.\n"
    )
    sent = send_mail(
        f"Your reservation at {tenant_name} is confirmed",
        body,
        None,
        [email],
        fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True),
    )
    if sent < 1:
        logger.warning("Reservation confirmed email not sent", extra={"target_email": mask_email(email)})
    return sent


def send_reservation_confirmed_email_by_ids(lead_id, tenant_id) -> int:
    """Id-based wrapper around send_reservation_confirmed_email so the confirmation email
    can be dispatched as an async task (accounts.tasks.enqueue) — used by the BULK
    owner-confirm path so confirming a batch of reservations doesn't block the request on
    sequential SMTP sends (the single-item path sends inline; a batch could be many).
    Loads the reservation Lead + tenant from the public schema; best-effort (never raises)."""
    try:
        from django_tenants.utils import schema_context, get_public_schema_name
        from sales.models import Lead
        from tenancy.models import Tenant
        with schema_context(get_public_schema_name()):
            lead = Lead.objects.filter(pk=lead_id).first()
            if lead is None or not (getattr(lead, "email", "") or "").strip() or not lead.cancel_token_hash:
                return 0
            tenant = Tenant.objects.filter(pk=tenant_id).first()
            if tenant is None:
                return 0
            # Heavy27-D rotation-on-resend (see OwnerReservationDetailView).
            # Heavy28-D: if the email does not go out, CAS-restore the
            # previous hash so the already-delivered manage link keeps
            # working (a newer rotation in between is never clobbered).
            _prev_hash = lead.cancel_token_hash
            lead.issue_cancel_token(save=True)
            _sent = send_reservation_confirmed_email(
                tenant, lead, build_reservation_manage_url(tenant, lead.cancel_token)
            )
            if not _sent and _prev_hash:
                Lead.objects.filter(
                    pk=lead.pk, cancel_token_hash=lead.cancel_token_hash,
                ).update(cancel_token_hash=_prev_hash)
            return _sent
    except Exception:  # noqa: BLE001 — best-effort notification, never break the caller/task
        logger.warning("send_reservation_confirmed_email_by_ids failed", exc_info=True)
        return 0


def build_owner_checklist(workspace_url: str, signin_url: str, activation_url: str, onboarding_url: str, public_menu_url: str):
    return [
        f"Open activation link and set password: {activation_url}",
        f"Sign in if you get logged out: {signin_url}",
        f"Complete onboarding wizard: {onboarding_url}",
        "Add brand info, categories, items, and theme.",
        f"Publish and verify your live page: {public_menu_url}",
        f"Owner dashboard after launch: {workspace_url}",
    ]


def build_activation_message(
    workspace_url: str,
    signin_url: str,
    activation_url: str,
    onboarding_url: str,
    public_menu_url: str,
    token: str,
    locale: str | None = None,
) -> str:
    # Heavy24-F: business-neutral (a shop is not a restaurant) and
    # en/fr/ar; ary falls back to fr (Darija copy native-gated).
    from accounts.messaging import mail_locale

    loc = mail_locale(locale)
    if loc == "fr":
        return (
            "Votre espace Kepoli est prêt.\n"
            "1. Ouvrez le lien d'activation et définissez votre mot de passe.\n"
            f"Activation : {activation_url}\n"
            "2. Continuez vers l'assistant de démarrage.\n"
            f"Démarrage : {onboarding_url}\n"
            "3. Connectez-vous plus tard avec ce lien si besoin.\n"
            f"Connexion : {signin_url}\n"
            "4. Publiez et vérifiez votre page publique.\n"
            f"Page publique : {public_menu_url}\n"
            f"Espace : {workspace_url}\n"
            f"Code d'activation : {token}\n"
            "Ouvrez d'abord le lien d'activation, terminez le démarrage, "
            "puis publiez votre page."
        )
    if loc == "ar":
        return (
            "مساحة Kepoli الخاصة بك جاهزة.\n"
            "1. افتح رابط التفعيل وعيّن كلمة المرور.\n"
            f"التفعيل: {activation_url}\n"
            "2. تابع إلى معالج البدء.\n"
            f"البدء: {onboarding_url}\n"
            "3. سجل الدخول لاحقا بهذا الرابط عند الحاجة.\n"
            f"تسجيل الدخول: {signin_url}\n"
            "4. انشر وتحقق من صفحتك العامة.\n"
            f"الصفحة العامة: {public_menu_url}\n"
            f"المساحة: {workspace_url}\n"
            f"رمز التفعيل: {token}\n"
            "افتح رابط التفعيل أولا، أكمل البدء، ثم انشر صفحتك."
        )
    return (
        "Your Kepoli workspace is ready.\n"
        "1. Open activation link and set your password.\n"
        f"Activation: {activation_url}\n"
        "2. Continue to onboarding.\n"
        f"Onboarding: {onboarding_url}\n"
        "3. Sign in later with this URL if needed.\n"
        f"Sign in: {signin_url}\n"
        "4. Publish and verify your public page.\n"
        f"Public page: {public_menu_url}\n"
        f"Workspace: {workspace_url}\n"
        f"Activation token: {token}\n"
        "Open the activation link first, complete onboarding, then publish your page."
    )


def send_activation_email(
    email: str,
    workspace_url: str,
    signin_url: str,
    activation_url: str,
    onboarding_url: str,
    public_menu_url: str,
    token: str,
    locale: str | None = None,
):
    from accounts.messaging import mail_locale

    loc = mail_locale(locale)
    if loc == "fr":
        subject = "Votre espace Kepoli est prêt"
        body = (
            "Bonjour,\n\n"
            "Votre espace Kepoli est prêt.\n"
            f"Lien d'activation : {activation_url}\n"
            f"Lien de démarrage : {onboarding_url}\n"
            f"Lien de connexion : {signin_url}\n"
            f"Lien de l'espace : {workspace_url}\n"
            f"Lien de la page publique : {public_menu_url}\n"
            f"Code d'activation : {token}\n\n"
            "Utilisez le lien d'activation pour définir votre mot de passe, "
            "terminez le démarrage, puis publiez votre page.\n\n"
            "Merci."
        )
    elif loc == "ar":
        subject = "مساحة Kepoli الخاصة بك جاهزة"
        body = (
            "مرحبا،\n\n"
            "مساحة Kepoli الخاصة بك جاهزة.\n"
            f"رابط التفعيل: {activation_url}\n"
            f"رابط البدء: {onboarding_url}\n"
            f"رابط تسجيل الدخول: {signin_url}\n"
            f"رابط المساحة: {workspace_url}\n"
            f"رابط الصفحة العامة: {public_menu_url}\n"
            f"رمز التفعيل: {token}\n\n"
            "استخدم رابط التفعيل لتعيين كلمة المرور، أكمل البدء، ثم "
            "انشر صفحتك.\n\n"
            "شكرا."
        )
    else:
        subject = "Your Kepoli workspace is ready"
        body = (
            "Hello,\n\n"
            "Your Kepoli workspace is ready.\n"
            f"Activation URL: {activation_url}\n"
            f"Onboarding URL: {onboarding_url}\n"
            f"Sign-in URL: {signin_url}\n"
            f"Workspace URL: {workspace_url}\n"
            f"Public page URL: {public_menu_url}\n"
            f"Activation token: {token}\n\n"
            "Use the activation URL to set your password, complete "
            "onboarding, then publish your page.\n\n"
            "Thank you."
        )
    sent = send_mail(
        subject,
        body,
        None,
        [email],
        fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True),
    )
    if sent < 1:
        logger.warning("Activation email not sent", extra={"target_email": mask_email(email)})
    return sent


def send_activation_whatsapp(
    phone: str,
    workspace_url: str,
    signin_url: str,
    activation_url: str,
    onboarding_url: str,
    public_menu_url: str,
    token: str,
    locale: str | None = None,
) -> str:
    if not phone:
        return ""
    message = build_activation_message(
        workspace_url,
        signin_url,
        activation_url,
        onboarding_url,
        public_menu_url,
        token,
        locale=locale,
    )
    # wa.me needs international digits only: raw "06…" is dead and a kept
    # "+" (wa.me/+212…) never resolves. Refuse unresolvable numbers.
    from accounts.phone import whatsapp_digits

    digits = whatsapp_digits(phone)
    if not digits:
        return ""
    return f"https://wa.me/{digits}?text={quote_plus(message)}"
