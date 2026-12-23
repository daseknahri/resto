# P3 POS table-session models (19 Dec 2026). Imported at the end of
# menu/models.py so migrations autodetect them under the `menu` app while
# keeping this track's diff out of the shared models body (sibling tracks
# edit models.py in parallel; Order gains its session FK there).
from django.db import models


class TableSession(models.Model):
    """One sitting at one physical table: OPEN -> DINING -> BILLING -> PAID
    -> DIRTY -> (waiter cleans) CLOSED, and the table is EMPTY again.

    Rounds are Orders (Order.session FK); the bill is the sum of rounds.
    TableLink.status is kept in sync as a derived mirror for the existing
    floor UI (occupied / dirty / open) -- this row is the truth.
    """

    class Status(models.TextChoices):
        OPEN = "open", "Open (seated, no round yet)"
        DINING = "dining", "Dining (rounds accumulating)"
        BILLING = "billing", "Billing (bill asked)"
        PAID = "paid", "Paid (guests leaving)"
        DIRTY = "dirty", "Dirty (needs cleaning)"
        CLOSED = "closed", "Closed (cleaned, table empty)"
        MERGED = "merged", "Merged into another session"

    class CloseReason(models.TextChoices):
        PAID = "paid", "Paid"
        WALKOUT = "walkout", "Walkout / unpaid force-close"
        VOID = "void", "Voided by manager"
        MERGED = "merged", "Merged"

    # Statuses that occupy the table: at most one per table (DB constraint).
    LIVE_STATUSES = (
        Status.OPEN, Status.DINING, Status.BILLING, Status.PAID, Status.DIRTY,
    )

    table = models.ForeignKey(
        "menu.TableLink", on_delete=models.PROTECT, related_name="sessions"
    )
    display_name = models.CharField(max_length=80, blank=True, default="")
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.OPEN, db_index=True
    )
    covers = models.PositiveSmallIntegerField(default=0)
    # Loose accounts.User refs (public schema), same pattern as Shift.user_id.
    opened_by_user_id = models.IntegerField(null=True, blank=True)
    assigned_waiter_user_id = models.IntegerField(null=True, blank=True, db_index=True)
    opened_via = models.CharField(
        max_length=16, default="waiter",
        help_text="waiter | qr_scan | qr_round",
    )
    # First unsigned round confirmed by a waiter: the session is physically
    # verified from then on (audit + future auto-confirm policy hook).
    waiter_verified_at = models.DateTimeField(null=True, blank=True)
    waiter_verified_by_user_id = models.IntegerField(null=True, blank=True)
    bill_requested_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    dirty_at = models.DateTimeField(null=True, blank=True)
    cleaned_at = models.DateTimeField(null=True, blank=True)
    cleaned_by_user_id = models.IntegerField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    close_reason = models.CharField(
        max_length=12, choices=CloseReason.choices, blank=True, default=""
    )
    close_note = models.CharField(max_length=300, blank=True, default="")
    merged_into = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="merged_from",
    )
    # Optimistic-lock version for offline merge/move/split conflicts.
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["table"],
                condition=models.Q(
                    status__in=["open", "dining", "billing", "paid", "dirty"]
                ),
                name="uniq_one_live_session_per_table",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "created_at"],
                         name="tablesession_status_created_idx"),
        ]

    def __str__(self) -> str:
        return f"Session({self.display_name or self.table_id}, {self.status})"


class SessionParticipant(models.Model):
    """A phone at the table. Unsigned guests store NO personal data: only a
    hash of a random browser token and a display label ("Guest 2"). Signed
    guests link their platform customer id (loose ref, public schema)."""

    session = models.ForeignKey(
        TableSession, on_delete=models.CASCADE, related_name="participants"
    )
    token_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    guest_label = models.CharField(max_length=40, blank=True, default="")
    customer_id = models.IntegerField(null=True, blank=True, db_index=True)
    seat = models.PositiveSmallIntegerField(default=0)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)
        constraints = [
            models.UniqueConstraint(
                fields=["session", "token_hash"],
                condition=models.Q(token_hash__gt=""),
                name="uniq_session_participant_token",
            ),
        ]

    def __str__(self) -> str:
        return f"Participant({self.guest_label or self.customer_id}, session={self.session_id})"


class SessionPayment(models.Model):
    """One tender against the session bill (cash / card TPE / wallet).

    Money truth stays on the rounds: every session payment is allocated
    oldest-round-first into OrderPayment ledger rows (note=session:<id>),
    so Z-report, drawer and revenue splits read it with zero double-count.
    This row is the session-level header + split audit.
    """

    class Method(models.TextChoices):
        WALLET = "wallet", "Wallet"
        CASH = "cash", "Cash"
        CARD = "card", "Card (TPE)"

    class SplitMode(models.TextChoices):
        FULL = "full", "Full / partial amount"
        SEAT = "seat", "By seat"
        ITEM = "item", "By item pick"
        EQUAL = "equal", "Equal shares"

    session = models.ForeignKey(
        TableSession, on_delete=models.PROTECT, related_name="payments"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(max_length=8, choices=Method.choices)
    split_mode = models.CharField(
        max_length=8, choices=SplitMode.choices, default=SplitMode.FULL
    )
    split_key = models.CharField(
        max_length=80, blank=True, default="",
        help_text="seat:<n> | equal:<n>/<total> | item:<ids> -- repeat guard.",
    )
    paid_item_ids = models.JSONField(default=list, blank=True)
    # Signed payer (wallet) or the customer a cash split belongs to.
    customer_id = models.IntegerField(null=True, blank=True, db_index=True)
    recorded_by_user_id = models.IntegerField(null=True, blank=True)
    recorded_by_name = models.CharField(max_length=80, blank=True, default="")
    note = models.CharField(max_length=120, blank=True, default="")
    idempotency_key = models.CharField(max_length=96, null=True, blank=True)
    # Heavy26 B: tender-intent hash (see OrderPayment) -- binds the
    # omitted-amount (full balance) intent vs an explicit partial.
    idempotency_fingerprint = models.CharField(
        max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="uniq_sessionpayment_idempotency_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.method} {self.amount} for session {self.session_id}"
