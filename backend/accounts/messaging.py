import logging

from django.conf import settings
from django.core.mail import EmailMessage, send_mail
from config.logging_utils import mask_email

logger = logging.getLogger("app.email")


def mail_locale(locale: str | None) -> str:
    """Normalise a mail locale to a shipped template (en/fr/ar).

    Heavy24-F: owner/customer mail was English-only. Darija (ary)
    mail copy is native-check gated and NOT invented here -- ary
    falls back to French, mirroring the ary UI catalog merging over
    FR. Unknown/blank stays English (no surprise language switch
    for legacy rows); callers pass profile.language (tenant mail)
    or the FE Accept-Language header (reset/OTP).
    """
    raw = (locale or "").strip().lower().split("-")[0].split("_")[0]
    if raw == "ary":
        return "fr"
    return raw if raw in ("en", "fr", "ar") else "en"


def _brand_https_base() -> str:
    """Server-authoritative ``https://host`` for links in CRON-sent mail.

    Marketing mail is sent from a scheduled job — there is NO request, so the
    unsubscribe host must come from a configured, server-authoritative setting,
    never request.get_host() (which honours the spoofable Host header).  Mirrors
    accounts.views._canonical_brand_host: BRAND_DOMAIN → PUBLIC_MENU_BASE_URL →
    TENANT_DOMAIN_SUFFIX → localhost.
    """
    from urllib.parse import urlparse as _urlparse

    brand = (getattr(settings, "BRAND_DOMAIN", "") or "").strip()
    host = ""
    if brand:
        host = brand.split("://")[-1].split("/")[0].split(":")[0]
    if not host:
        pub = (getattr(settings, "PUBLIC_MENU_BASE_URL", "") or "").strip()
        if pub:
            host = _urlparse(pub if "://" in pub else f"https://{pub}").hostname or ""
    if not host:
        host = (getattr(settings, "TENANT_DOMAIN_SUFFIX", "") or "").strip()
    if not host:
        host = "localhost"
    return f"https://{host}"


def send_password_reset_email(email: str, reset_url: str, token: str, locale: str | None = None):
    loc = mail_locale(locale)
    if loc == "fr":
        subject = "Réinitialisez le mot de passe de votre compte Kepoli"
        body = (
            "Bonjour,\n\n"
            "Nous avons reçu une demande de réinitialisation de votre mot de passe.\n"
            f"Lien de réinitialisation : {reset_url}\n"
            f"Code de réinitialisation : {token}\n\n"
            "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.\n"
        )
    elif loc == "ar":
        subject = "إعادة تعيين كلمة مرور حساب Kepoli"
        body = (
            "مرحبا،\n\n"
            "توصلنا بطلب لإعادة تعيين كلمة المرور الخاصة بك.\n"
            f"رابط إعادة التعيين: {reset_url}\n"
            f"رمز إعادة التعيين: {token}\n\n"
            "إذا لم تطلب هذا، يمكنك تجاهل هذه الرسالة.\n"
        )
    else:
        subject = "Reset your Kepoli account password"
        body = (
            "Hello,\n\n"
            "We received a request to reset your password.\n"
            f"Reset URL: {reset_url}\n"
            f"Reset token: {token}\n\n"
            "If you did not request this, you can ignore this message.\n"
        )
    sent = send_mail(
        subject,
        body,
        None,
        [email],
        fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True),
    )
    if sent < 1:
        logger.warning("Password reset email not sent", extra={"target_email": mask_email(email)})
    return sent


def send_otp_email(email: str, code: str, locale: str | None = None):
    loc = mail_locale(locale)
    if loc == "fr":
        subject = "Votre code de vérification"
        body = (
            "Bonjour,\n\n"
            f"Votre code de vérification à usage unique est : {code}\n\n"
            "Ce code expire dans 5 minutes.\n\n"
            "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.\n"
        )
    elif loc == "ar":
        subject = "رمز التحقق الخاص بك"
        body = (
            "مرحبا،\n\n"
            f"رمز التحقق لمرة واحدة هو: {code}\n\n"
            "ينتهي هذا الرمز بعد 5 دقائق.\n\n"
            "إذا لم تطلب هذا، يمكنك تجاهل هذه الرسالة.\n"
        )
    else:
        subject = "Your verification code"
        body = (
            "Hello,\n\n"
            f"Your one-time verification code is: {code}\n\n"
            "This code expires in 5 minutes.\n\n"
            "If you did not request this, you can ignore this message.\n"
        )
    sent = send_mail(
        subject,
        body,
        None,
        [email],
        fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True),
    )
    if sent < 1:
        logger.warning("OTP email not sent", extra={"target_email": mask_email(email)})
    return sent


def send_marketing_email(
    email: str,
    subject: str,
    body: str,
    tenant_name: str = "",
    customer_id=None,
    tenant_id=None,
):
    """Send a plain-text promotional/retention email (win-back nudge or owner campaign).

    EMAIL_FAIL_SILENTLY honoured, logs on a 0 send count, returns the number of
    messages delivered (0 or 1) — same contract as before.

    B1-followup (deliverability + CAN-SPAM/Gmail/Yahoo bulk-sender compliance):
    promotional mail must carry a working ONE-CLICK unsubscribe.  We mint a
    signed per-recipient token from ``customer_id`` and attach:

      * ``List-Unsubscribe`` — both an https POST endpoint and a mailto fallback
      * ``List-Unsubscribe-Post: List-Unsubscribe=One-Click`` (RFC 8058)
      * a visible unsubscribe line in the body with the same https URL.

    The unsubscribe host is taken from a server-authoritative setting (these are
    sent from a CRON — there is no request), never request.get_host().  When
    ``customer_id`` is omitted the headers/link are skipped (the message still
    keeps the "manage in your Kepoli account" opt-out line); callers should
    always pass it.
    """
    who = tenant_name or "this business"

    unsubscribe_url = ""
    if customer_id is not None:
        if tenant_id is not None:
            from .unsubscribe import make_tenant_unsubscribe_token
            token = make_tenant_unsubscribe_token(customer_id, tenant_id)
        else:
            from .unsubscribe import make_unsubscribe_token
            token = make_unsubscribe_token(customer_id)
        unsubscribe_url = f"{_brand_https_base()}/api/unsubscribe/{token}/"

    body_lines = [
        body,
        "",
        f"You're receiving this because you opted into promotions from {who}; "
        "manage notifications in your Kepoli account.",
    ]
    if unsubscribe_url:
        body_lines.append(f"Unsubscribe from promotional emails: {unsubscribe_url}")
    full_body = "\n".join(body_lines) + "\n"

    headers = {}
    if unsubscribe_url:
        support = (
            getattr(settings, "SUPPORT_EMAIL", "")
            or getattr(settings, "DEFAULT_FROM_EMAIL", "")
            or "support@kepoli.app"
        )
        headers["List-Unsubscribe"] = (
            f"<{unsubscribe_url}>, <mailto:{support}?subject=unsubscribe>"
        )
        # RFC 8058: lets the mailbox provider's UI unsubscribe with a single POST.
        headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    msg = EmailMessage(
        subject=subject,
        body=full_body,
        from_email=None,  # → DEFAULT_FROM_EMAIL
        to=[email],
        headers=headers,
    )
    sent = msg.send(fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True))
    if sent < 1:
        logger.warning("Marketing email not sent", extra={"target_email": mask_email(email)})
    return sent


def send_renewal_reminder_email(
    email: str,
    tenant_name: str,
    grace_days: int,
    subscription_end_date: str | None = None,
    stage: str | None = None,
    amount_due: str | None = None,
    currency: str = "MAD",
    due_date: str | None = None,
    grace_ends_at: str | None = None,
    billing_url: str | None = None,
    locale: str | None = None,
) -> int:
    """Billing reminder to the business owner (21 Dec cadence).

    Stages: trial_ending (3d/1d before trial end), due_soon (invoice
    due within 3 days), grace (overdue,
    grace_days left before suspension), suspended (weekly repeat).
    Legacy callers pass only grace_days/subscription_end_date and get
    the original lapsed wording. Amount is the arrears total when
    stacked invoices exist -- never just the oldest month.

    Heavy24-F: en/fr/ar templates (locale from the tenant profile
    language via sales.messaging.tenant_mail_locale; ary -> fr,
    Darija mail copy stays native-check gated) and business-neutral
    wording -- a shop owner no longer reads "your menu".
    """
    loc = mail_locale(locale)
    brand_base = _brand_https_base()
    # Newwork23 B: link the tenant's own billing tab, never /admin.
    pay_url = (billing_url or "").strip() or (
        f"{brand_base}/signin?next=/owner/profile?tab=billing"
    )
    # Heavy36-D: canonical + bounded (see sales.billing cash lane);
    # a superscript/Arabic env value mailed a dead wa.me link.
    from .phone import ascii_phone_digits

    _wa_digits = ascii_phone_digits(
        getattr(settings, "KEPOLI_CASH_WHATSAPP", "") or "")
    if not 7 <= len(_wa_digits) <= 15:
        _wa_digits = ""
    if loc == "fr":
        end_note = (
            f"\nVotre abonnement s'est terminé le : {subscription_end_date}\n"
            if subscription_end_date else ""
        )
        amount_note = (
            f"\nMontant dû : {amount_due} {currency}"
            + (f" (échéance {due_date})" if due_date else "")
            + "\n"
            if amount_due else ""
        )
        if stage == "trial_ending":
            subject = f"Votre essai gratuit {tenant_name} se termine bientôt"
            lead = (
                f"Votre essai gratuit Kepoli pour {tenant_name} se termine"
                f"{f' le {due_date}' if due_date else ' bientôt'}.{amount_note}"
                "Payez en espèces ou par virement depuis votre page de "
                "facturation avant la fin pour que votre page et vos "
                "commandes continuent sans interruption.\n\n"
            )
        elif stage == "due_soon":
            subject = f"Rappel : le paiement de votre abonnement {tenant_name} arrive bientôt"
            lead = (
                f"Le paiement de votre abonnement Kepoli pour {tenant_name} "
                f"est dû{f' le {due_date}' if due_date else ' bientôt'}.{amount_note}"
                "Payez en espèces ou par virement depuis votre page de "
                "facturation pour que votre page et vos commandes "
                "continuent sans interruption.\n\n"
            )
        elif stage == "suspended":
            subject = f"Action requise : abonnement {tenant_name} suspendu - paiement en retard"
            lead = (
                f"Votre abonnement Kepoli pour {tenant_name} est suspendu "
                f"car le paiement est en retard.{amount_note}"
                "Votre page publique et les commandes sont bloquées "
                "jusqu'à l'enregistrement du paiement. Vous pouvez "
                "toujours vous connecter, ouvrir la facturation et "
                "exporter vos données.\n\n"
            )
        elif stage == "grace":
            subject = f"Action requise : renouvelez votre abonnement {tenant_name}"
            # Heavy24 D x F union: 0 days left = last grace day,
            # in every mail locale (native check owed fr/ar).
            _remaining = (
                "Aujourd'hui est le dernier jour de votre délai de grâce"
                if grace_days == 0
                else f"Il vous reste {grace_days} jour(s)"
            )
            lead = (
                f"Le paiement de votre abonnement Kepoli pour {tenant_name} "
                f"est en retard.{amount_note}"
                f"{_remaining}"
                f"{f' (fin du délai de grâce le {grace_ends_at})' if grace_ends_at else ''} "
                "avant la suspension de votre compte.\n\n"
            )
        else:
            subject = f"Action requise : renouvelez votre abonnement {tenant_name}"
            lead = (
                f"Votre abonnement Kepoli pour {tenant_name} a expiré.{end_note}\n"
                f"Il vous reste {grace_days} jour(s) avant la suspension "
                "de votre compte.\n\n"
            )
        support_note = (
            f"Une question, ou un paiement en espèces ? Écrivez au support "
            f"Kepoli sur WhatsApp : https://wa.me/{_wa_digits}\n\n"
            if _wa_digits else ""
        )
        body = (
            "Bonjour,\n\n"
            f"{lead}"
            "Ouvrez votre page de facturation pour payer en espèces ou "
            f"par virement :\n{pay_url}\n\n"
            f"{support_note}"
            "Si vous avez déjà renouvelé, ignorez ce message.\n"
        )
    elif loc == "ar":
        end_note = (
            f"\nانتهى اشتراكك بتاريخ: {subscription_end_date}\n"
            if subscription_end_date else ""
        )
        amount_note = (
            f"\nالمبلغ المستحق: {amount_due} {currency}"
            + (f" (الاستحقاق {due_date})" if due_date else "")
            + "\n"
            if amount_due else ""
        )
        if stage == "trial_ending":
            subject = f"تجربتك المجانية {tenant_name} تنتهي قريبا"
            lead = (
                f"تنتهي تجربتك المجانية في Kepoli لـ {tenant_name}"
                f"{f' بتاريخ {due_date}' if due_date else ' قريبا'}.{amount_note}"
                "ادفع نقدا أو بتحويل بنكي من صفحة الفوترة قبل انتهائها "
                "حتى تستمر صفحتك وطلباتك دون انقطاع.\n\n"
            )
        elif stage == "due_soon":
            subject = f"تذكير: دفع اشتراك {tenant_name} يقترب"
            lead = (
                f"دفع اشتراك Kepoli لـ {tenant_name} مستحق"
                f"{f' بتاريخ {due_date}' if due_date else ' قريبا'}.{amount_note}"
                "ادفع نقدا أو بتحويل بنكي من صفحة الفوترة حتى تستمر "
                "صفحتك وطلباتك دون انقطاع.\n\n"
            )
        elif stage == "suspended":
            subject = f"إجراء مطلوب: اشتراك {tenant_name} موقوف - الدفع متأخر"
            lead = (
                f"اشتراك Kepoli لـ {tenant_name} موقوف لأن الدفع "
                f"متأخر.{amount_note}"
                "صفحتك العامة والطلبات محجوبة حتى يتم تسجيل الدفع. "
                "يمكنك دائما تسجيل الدخول وفتح الفوترة وتصدير "
                "بياناتك.\n\n"
            )
        elif stage == "grace":
            subject = f"إجراء مطلوب: جدد اشتراك {tenant_name}"
            # Heavy24 D x F union: 0 days left = last grace day,
            # in every mail locale (native check owed fr/ar).
            _remaining = (
                'اليوم هو آخر يوم في فترة السماح'
                if grace_days == 0
                else f"تبقى لك {grace_days} يوم/أيام"
            )
            lead = (
                f"دفع اشتراك Kepoli لـ {tenant_name} متأخر.{amount_note}"
                f"{_remaining}"
                f"{f' (تنتهي مهلة السماح بتاريخ {grace_ends_at})' if grace_ends_at else ''} "
                "قبل إيقاف حسابك.\n\n"
            )
        else:
            subject = f"إجراء مطلوب: جدد اشتراك {tenant_name}"
            lead = (
                f"انتهى اشتراك Kepoli لـ {tenant_name}.{end_note}\n"
                f"تبقى لك {grace_days} يوم/أيام قبل إيقاف حسابك.\n\n"
            )
        support_note = (
            f"عندك سؤال أو تريد الدفع نقدا؟ راسل دعم Kepoli على "
            f"واتساب: https://wa.me/{_wa_digits}\n\n"
            if _wa_digits else ""
        )
        body = (
            "مرحبا،\n\n"
            f"{lead}"
            "افتح صفحة الفوترة للدفع نقدا أو بتحويل بنكي:\n"
            f"{pay_url}\n\n"
            f"{support_note}"
            "إذا كنت قد جددت بالفعل، تجاهل هذه الرسالة.\n"
        )
    else:
        end_note = (
            f"\nYour subscription ended on: {subscription_end_date}\n"
            if subscription_end_date else ""
        )
        amount_note = (
            f"\nAmount due: {amount_due} {currency}"
            + (f" (due {due_date})" if due_date else "")
            + "\n"
            if amount_due else ""
        )
        if stage == "trial_ending":
            subject = f"Your {tenant_name} free trial ends soon"
            lead = (
                f"Your free Kepoli trial for {tenant_name} ends"
                f"{f' on {due_date}' if due_date else ' soon'}.{amount_note}"
                "Pay in cash or by bank transfer from your billing page "
                "before it ends so your page and ordering keep running "
                "without interruption.\n\n"
            )
        elif stage == "due_soon":
            subject = f"Reminder: your {tenant_name} subscription payment is due soon"
            lead = (
                f"Your Kepoli subscription payment for {tenant_name} is due"
                f"{f' on {due_date}' if due_date else ' soon'}.{amount_note}"
                "Pay in cash or by bank transfer from your billing page "
                "so your page and ordering keep running without "
                "interruption.\n\n"
            )
        elif stage == "suspended":
            subject = f"Action required: {tenant_name} subscription suspended - payment overdue"
            lead = (
                f"Your Kepoli subscription for {tenant_name} is suspended "
                f"because payment is overdue.{amount_note}"
                "Your public page and ordering are blocked until payment "
                "is recorded. You can still sign in, open billing and "
                "export your data.\n\n"
            )
        elif stage == "grace":
            subject = f"Action required: renew your {tenant_name} subscription"
            # Heavy24 D x F union: 0 days left = last grace day,
            # in every mail locale (native check owed fr/ar).
            _remaining = (
                'Today is the last day of your grace period'
                if grace_days == 0
                else f"You have {grace_days} day(s) remaining"
            )
            lead = (
                f"Your Kepoli subscription payment for {tenant_name} is "
                f"overdue.{amount_note}"
                f"{_remaining}"
                f"{f' (grace ends {grace_ends_at})' if grace_ends_at else ''} "
                "before your account is suspended.\n\n"
            )
        else:
            subject = f"Action required: renew your {tenant_name} subscription"
            lead = (
                f"Your Kepoli subscription for {tenant_name} has "
                f"lapsed.{end_note}\n"
                f"You have {grace_days} day(s) remaining before your "
                "account is suspended.\n\n"
            )
        support_note = (
            f"Questions, or paying in cash? Message Kepoli support on "
            f"WhatsApp: https://wa.me/{_wa_digits}\n\n"
            if _wa_digits else ""
        )
        body = (
            "Hello,\n\n"
            f"{lead}"
            "Open your billing page to pay in cash or by bank "
            f"transfer:\n{pay_url}\n\n"
            f"{support_note}"
            "If you have already renewed, please disregard this message.\n"
        )
    sent = send_mail(
        subject,
        body,
        None,
        [email],
        fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True),
    )
    if sent < 1:
        logger.warning(
            "Renewal reminder email not sent",
            extra={"target_email": mask_email(email), "tenant_name": tenant_name},
        )
    return sent
