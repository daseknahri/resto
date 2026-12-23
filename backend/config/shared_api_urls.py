from django.urls import include, path
from django.urls.resolvers import URLResolver
from rest_framework import routers

from accounts.og_views import OGView
from accounts.private_media import (
    AdminDriverDocViewUrlView,
    DriverOwnDocViewUrlView,
    PrivateMediaServeView,
)
from accounts.ride_views import (
    RideEstimateView,
    RideCreateView,
    RideActiveView,
    RideHistoryView,
    RideCancelView,
    RideRateView,
    RideTipView,
    DriverRideListView,
    DriverRideHistoryView,
    DriverRideAcceptView,
    DriverRideStatusView,
    DriverDocUploadView,
    DriverRateRideView,
    AdminRideListView,
    AdminCarApprovalView,
    RecipientTrackView,
    RideTrackLinkView,
)
from accounts.mfa_views import (
    MFASetupView,
    MFAConfirmView,
    MFAVerifyView,
    MFADisableView,
    MFAStatusView,
)
from accounts.views import (
    ActivationView,
    CustomerTopUpAttemptsView,
    CustomerTopUpIntentView,
    CustomerTopUpStatusView,
    CustomerTopUpWebhookView,
    AdminCreateDeliveryJobView,
    AdminDeliveryJobActionView,
    AdminDeliveryJobListView,
    AdminDeliveryZoneDetailView,
    AdminDeliveryZoneListCreateView,
    AdminDriverEarningsView,
    AdminDriverListView,
    AdminDriverApprovalView,
    AdminDriverIncidentsView,
    AdminDriverShiftsView,
    AdminDeliveryZoneCheckView,
    DriverEarningsView,
    DriverDeliveriesView,
    DriverDestinationView,
    DriverShiftsView,
    DriverSupportView,
    AdminFlashSaleDetailView,
    AdminPlatformAnalyticsView,
    AdminFlashSaleListCreateView,
    AdminCustomerCreditView,
    AdminCustomerDetailView,
    AdminCustomerListView,
    AdminRatingModerationView,
    AdminCustomerOrdersView,
    AdminCashTopupView,
    AdminFundTenantView,
    AdminPlatformSettingsView,
    AdminSettleCommissionView,
    AdminTenantCustomerLinkView,
    AdminTenantCustomerUnlinkView,
    AdminWalletBonusView,
    AdminWalletVoucherView,
    AdminWalletVoucherRevokeView,
    CustomerWalletRedeemVoucherView,
    CustomerWalletTransferView,
    CustomerEmailRequestView,
    CustomerEmailVerifyView,
    CustomerProfileUpdateView,
    CustomerGoogleAuthView,
    CustomerBusinessesView,
    CustomerBusinessFollowView,
    CustomerClaimOrderView,
    CustomerMarketplaceOrdersView,
    CustomerReservationsView,
    CustomerActiveItemsView,
    CustomerNotificationsView,
    CustomerNotificationsMarkReadView,
    CustomerOrdersView,
    CustomerPhoneRequestView,
    CustomerPhoneVerifyView,
    CustomerServiceProfilesView,
    CustomerServicesView,
    CustomerSessionView,
    CustomerWalletPayTokenView,
    CustomerWalletChargeRequestsView,
    CustomerWalletChargeApproveView,
    CustomerWalletChargeDeclineView,
    CustomerPushVapidKeyView,
    CustomerPushSubscribeView,
    CustomerWalletView,
    CustomerSavedAddressListCreateView,
    CustomerSavedAddressDeleteView,
    CustomerLinkReferralView,
    ReferralCodeLookupView,
    DeliveryRatingView,
    MarketplaceOrderRatingView,
    DriverJobAcceptView,
    DriverJobDeclineView,
    DriverJobListView,
    DriverJobStatusUpdateView,
    DriverJobReleaseView,
    DriverJobContactAttemptView,
    DriverPositionUpdateView,
    DriverRegisterView,
    DriverStatusView,
    MarketplaceView,
    MarketplaceMenuView,
    MarketplacePlaceOrderView,
    MarketplaceOrderStatusView,
    MarketplaceOrderCancelView,
    DriverCashoutView,
    DriverCashoutCancelView,
    DriverCashoutHistoryView,
    DriverCashHandInView,
    DriverCashHandInCancelView,
    AdminDriverCashBoardView,
    AdminDriverCashHandInActionView,
    AdminResolveFrozenJobView,
    OrderTrackingView,
    LoginView,
    LogoutView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    SessionView,
    CustomerDataExportView,
    CustomerErasureRequestView,
    EmailSuppressionWebhookView,
)
from config.api import health_view
from sales.billing_views import (
    AdminBillingInvoicesView,
    AdminHealInvoiceAmountView,
    AdminHealInvoicePeriodView,
    AdminRecordCashView,
    AdminReissueInvoiceView,
    AdminReversePaymentView,
    AdminVoidInvoiceView,
    OwnerBillingView,
    PublicSignupView,
)
from menu.views import AdminWalletListView, AnalyticsEventIngestView
from accounts.views import AdminSharedWalletSettlementView
from sales.views import (
    AdminReservationAlertsView,
    AdminPlanFeatureFlagListView,
    AdminPlanFeatureFlagUpdateView,
    AdminTenantDeliveryView,
    AdminTenantLifecycleView,
    AdminTenantListView,
    AdminTenantLiveOrdersView,
    AdminTenantSettingsExportView,
    AdminTenantSettingsImportView,
    AdminTenantTimelineView,
    AdminTierUpgradeRequestDecisionView,
    AdminTierUpgradeRequestListView,
    AdminAuditLogViewSet,
    LeadOnboardingPackageView,
    LeadProvisionPreviewView,
    LeadResendActivationView,
    LeadViewSet,
    PublicPlanPricingView,
    PublicReservationManageView,
    ProvisionLeadViewSet,
    ProvisioningJobViewSet,
    SelfServiceResendActivationView,
)

shared_api_router = routers.DefaultRouter()
shared_api_router.register(r"leads", LeadViewSet, basename="lead")
shared_api_router.register(r"lead-provision", ProvisionLeadViewSet, basename="lead-provision")
shared_api_router.register(r"provision-jobs", ProvisioningJobViewSet, basename="provision-jobs")
shared_api_router.register(r"admin-audit-logs", AdminAuditLogViewSet, basename="admin-audit-logs")

shared_api_urlpatterns = [
    path("api/og/", OGView.as_view(), name="og"),
    path("api/health/", health_view, name="health"),
    path("api/activate/", ActivationView.as_view(), name="activate"),
    path("api/login/", LoginView.as_view(), name="login"),
    path("api/logout/", LogoutView.as_view(), name="logout"),
    path("api/session/", SessionView.as_view(), name="session"),
    path("api/password-reset/request/", PasswordResetRequestView.as_view(), name="password-reset-request"),
    path("api/password-reset/confirm/", PasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    path("api/analytics/events/", AnalyticsEventIngestView.as_view(), name="analytics-events"),
    path("api/public/plans/", PublicPlanPricingView.as_view(), name="public-plan-pricing"),
    # Kepoli self-signup auto-provision + cash billing (16 Dec 2026).
    path("api/public/signup/", PublicSignupView.as_view(), name="public-signup"),
    path("api/owner/billing/", OwnerBillingView.as_view(), name="owner-billing"),
    path("api/admin/billing/invoices/", AdminBillingInvoicesView.as_view(), name="admin-billing-invoices"),
    path(
        "api/admin/billing/invoices/<int:invoice_id>/record-cash/",
        AdminRecordCashView.as_view(),
        name="admin-billing-record-cash",
    ),
    path(
        "api/admin/billing/invoices/<int:invoice_id>/reverse-payment/",
        AdminReversePaymentView.as_view(),
        name="admin-billing-reverse-payment",
    ),
    path(
        "api/admin/billing/invoices/<int:invoice_id>/reissue/",
        AdminReissueInvoiceView.as_view(),
        name="admin-billing-reissue",
    ),
    path(
        "api/admin/billing/invoices/<int:invoice_id>/heal-period/",
        AdminHealInvoicePeriodView.as_view(),
        name="admin-billing-heal-period",
    ),
    path(
        "api/admin/billing/invoices/<int:invoice_id>/heal-amount/",
        AdminHealInvoiceAmountView.as_view(),
        name="admin-billing-heal-amount",
    ),
    path(
        "api/admin/billing/invoices/<int:invoice_id>/void/",
        AdminVoidInvoiceView.as_view(),
        name="admin-billing-void-invoice",
    ),
    path("api/public/email/suppression/", EmailSuppressionWebhookView.as_view(), name="email-suppression-webhook"),
    path("api/reservations/manage/<uuid:token>/", PublicReservationManageView.as_view(), name="reservation-manage"),
    path("api/customer/session/", CustomerSessionView.as_view(), name="customer-session"),
    path("api/customer/services/", CustomerServicesView.as_view(), name="customer-services"),
    path("api/customer/active/", CustomerActiveItemsView.as_view(), name="customer-active-items"),
    path("api/customer/notifications/", CustomerNotificationsView.as_view(), name="customer-notifications"),
    path("api/customer/notifications/mark-read/", CustomerNotificationsMarkReadView.as_view(), name="customer-notifications-mark-read"),
    path("api/customer/service-profiles/", CustomerServiceProfilesView.as_view(), name="customer-service-profiles"),
    path("api/customer/my-data/", CustomerDataExportView.as_view(), name="customer-my-data"),
    path("api/customer/request-erasure/", CustomerErasureRequestView.as_view(), name="customer-request-erasure"),
    path("api/customer/topup/intent/", CustomerTopUpIntentView.as_view(), name="customer-topup-intent"),
    path("api/customer/topup/webhook/", CustomerTopUpWebhookView.as_view(), name="customer-topup-webhook"),
    path("api/customer/topup/status/", CustomerTopUpStatusView.as_view(), name="customer-topup-status"),
    path("api/customer/topup/attempts/", CustomerTopUpAttemptsView.as_view(), name="customer-topup-attempts"),
    path("api/customer/auth/phone/request/", CustomerPhoneRequestView.as_view(), name="customer-phone-request"),
    path("api/customer/auth/phone/verify/", CustomerPhoneVerifyView.as_view(), name="customer-phone-verify"),
    path("api/customer/auth/google/", CustomerGoogleAuthView.as_view(), name="customer-google-auth"),
    path("api/customer/auth/email/request/", CustomerEmailRequestView.as_view(), name="customer-email-request"),
    path("api/customer/auth/email/verify/", CustomerEmailVerifyView.as_view(), name="customer-email-verify"),
    path("api/customer/orders/", CustomerOrdersView.as_view(), name="customer-orders"),
    path("api/customer/orders/all/", CustomerMarketplaceOrdersView.as_view(), name="customer-orders-all"),
    path("api/customer/orders/claim/", CustomerClaimOrderView.as_view(), name="customer-orders-claim"),
    path("api/customer/businesses/", CustomerBusinessesView.as_view(), name="customer-businesses"),
    path("api/customer/businesses/follow/", CustomerBusinessFollowView.as_view(), name="customer-businesses-follow"),
    path("api/customer/profile/", CustomerProfileUpdateView.as_view(), name="customer-profile-update"),
    path("api/customer/wallet/", CustomerWalletView.as_view(), name="customer-wallet"),
    path("api/customer/addresses/", CustomerSavedAddressListCreateView.as_view(), name="customer-addresses"),
    path("api/customer/addresses/<int:address_id>/", CustomerSavedAddressDeleteView.as_view(), name="customer-address-delete"),
    path("api/customer/reservations/", CustomerReservationsView.as_view(), name="customer-reservations"),
    path("api/marketplace/", MarketplaceView.as_view(), name="marketplace"),
    path("api/marketplace/menu/<slug:slug>/", MarketplaceMenuView.as_view(), name="marketplace-menu"),
    path("api/marketplace/order/", MarketplacePlaceOrderView.as_view(), name="marketplace-order"),
    path("api/marketplace/order/<str:order_number>/cancel/", MarketplaceOrderCancelView.as_view(), name="marketplace-order-cancel"),
    path("api/marketplace/order/<str:order_number>/", MarketplaceOrderStatusView.as_view(), name="marketplace-order-status"),
    path("api/admin/customers/", AdminCustomerListView.as_view(), name="admin-customers"),
    path("api/admin/rating-moderation/", AdminRatingModerationView.as_view(), name="admin-rating-moderation"),
    path("api/admin/rating-moderation/<int:report_id>/action/", AdminRatingModerationView.as_view(), name="admin-rating-moderation-action"),
    path("api/admin/customers/<int:customer_id>/", AdminCustomerDetailView.as_view(), name="admin-customer-detail"),
    path("api/admin/customers/<int:customer_id>/credit/", AdminCustomerCreditView.as_view(), name="admin-customer-credit"),
    path("api/admin/customers/<int:customer_id>/orders/", AdminCustomerOrdersView.as_view(), name="admin-customer-orders"),
    path("api/admin/wallet/bonus/", AdminWalletBonusView.as_view(), name="admin-wallet-bonus"),
    path("api/admin/wallet/fund-tenant/", AdminFundTenantView.as_view(), name="admin-wallet-fund-tenant"),
    path("api/admin/wallet/cash-topup/", AdminCashTopupView.as_view(), name="admin-wallet-cash-topup"),
    path("api/admin/wallet/settle-commission/", AdminSettleCommissionView.as_view(), name="admin-wallet-settle-commission"),
    path("api/admin/tenants/<int:tenant_id>/link-customer/", AdminTenantCustomerLinkView.as_view(), name="admin-tenant-link-customer"),
    path("api/admin/tenants/<int:tenant_id>/unlink-customer/", AdminTenantCustomerUnlinkView.as_view(), name="admin-tenant-unlink-customer"),
    path("api/admin/settings/", AdminPlatformSettingsView.as_view(), name="admin-platform-settings"),
    path("api/admin/wallets/", AdminWalletListView.as_view(), name="admin-wallets"),
    path("api/admin/wallet/settlement/", AdminSharedWalletSettlementView.as_view(), name="admin-shared-wallet-settlement"),
    path("api/admin/wallet/vouchers/", AdminWalletVoucherView.as_view(), name="admin-wallet-vouchers"),
    path("api/admin/wallet/vouchers/<int:voucher_id>/revoke/", AdminWalletVoucherRevokeView.as_view(), name="admin-wallet-voucher-revoke"),
    path("api/customer/wallet/pay-token/", CustomerWalletPayTokenView.as_view(), name="customer-wallet-pay-token"),
    path("api/customer/wallet/charge-requests/", CustomerWalletChargeRequestsView.as_view(), name="customer-wallet-charge-requests"),
    path("api/customer/wallet/charge-requests/<int:request_id>/approve/", CustomerWalletChargeApproveView.as_view(), name="customer-wallet-charge-approve"),
    path("api/customer/wallet/charge-requests/<int:request_id>/decline/", CustomerWalletChargeDeclineView.as_view(), name="customer-wallet-charge-decline"),
    path("api/customer/push-vapid-key/", CustomerPushVapidKeyView.as_view(), name="customer-push-vapid-key"),
    path("api/customer/push-subscribe/", CustomerPushSubscribeView.as_view(), name="customer-push-subscribe"),
    path("api/customer/wallet/redeem-voucher/", CustomerWalletRedeemVoucherView.as_view(), name="customer-wallet-redeem-voucher"),
    path("api/customer/wallet/transfer/", CustomerWalletTransferView.as_view(), name="customer-wallet-transfer"),
    path("api/customer/link-referral/", CustomerLinkReferralView.as_view(), name="customer-link-referral"),
    path("api/referral/<str:code>/", ReferralCodeLookupView.as_view(), name="referral-code-lookup"),
    path("api/admin/flash-sales/", AdminFlashSaleListCreateView.as_view(), name="admin-flash-sales"),
    path("api/admin/flash-sales/<int:fs_id>/", AdminFlashSaleDetailView.as_view(), name="admin-flash-sale-detail"),
    path("api/admin/delivery-zones/", AdminDeliveryZoneListCreateView.as_view(), name="admin-delivery-zones"),
    path("api/admin/delivery-zones/check/", AdminDeliveryZoneCheckView.as_view(), name="admin-delivery-zone-check"),
    path("api/admin/delivery-zones/<int:zone_id>/", AdminDeliveryZoneDetailView.as_view(), name="admin-delivery-zone-detail"),
    path("api/admin/drivers/", AdminDriverListView.as_view(), name="admin-drivers"),
    # P0-4 private media: per-view signed-URL mints + the signed serve
    # endpoint. Stored KYC/proof paths themselves are never servable.
    path("api/admin/drivers/<int:driver_id>/docs/<str:kind>/view/", AdminDriverDocViewUrlView.as_view(), name="admin-driver-doc-view"),
    path("api/driver/docs/<str:kind>/view/", DriverOwnDocViewUrlView.as_view(), name="driver-doc-view"),
    path("api/private-media/<str:token>/", PrivateMediaServeView.as_view(), name="private-media-serve"),
    path("api/admin/drivers/<int:driver_id>/earnings/", AdminDriverEarningsView.as_view(), name="admin-driver-earnings"),
    path("api/admin/drivers/<int:driver_id>/payout/", AdminDriverEarningsView.as_view(), name="admin-driver-payout"),
    path("api/admin/drivers/<int:driver_id>/approve/", AdminDriverApprovalView.as_view(), name="admin-driver-approve"),
    path("api/admin/drivers/<int:driver_id>/reject/", AdminDriverApprovalView.as_view(), name="admin-driver-reject"),
    path("api/admin/drivers/<int:driver_id>/suspend/", AdminDriverApprovalView.as_view(), name="admin-driver-suspend"),
    path("api/admin/drivers/<int:driver_id>/car-approve/", AdminCarApprovalView.as_view(), name="admin-driver-car-approve"),
    path("api/admin/drivers/<int:driver_id>/car-reject/", AdminCarApprovalView.as_view(), name="admin-driver-car-reject"),
    path("api/admin/platform-analytics/", AdminPlatformAnalyticsView.as_view(), name="admin-platform-analytics"),
    path("api/admin/delivery-jobs/", AdminDeliveryJobListView.as_view(), name="admin-delivery-jobs"),
    path("api/admin/delivery-jobs/create/", AdminCreateDeliveryJobView.as_view(), name="admin-delivery-job-create"),
    path("api/admin/delivery-jobs/<int:job_id>/action/", AdminDeliveryJobActionView.as_view(), name="admin-delivery-job-action"),
    path("api/admin/delivery-jobs/<int:job_id>/resolve-frozen/", AdminResolveFrozenJobView.as_view(), name="admin-delivery-job-resolve-frozen"),
    # Wave D-A COD cash safety: admin cash board + hand-in confirmation.
    path("api/admin/driver-cash/", AdminDriverCashBoardView.as_view(), name="admin-driver-cash-board"),
    path("api/admin/driver-cash/handins/<int:handin_id>/action/", AdminDriverCashHandInActionView.as_view(), name="admin-driver-cash-handin-action"),
    path("api/driver/register/", DriverRegisterView.as_view(), name="driver-register"),
    path("api/driver/status/", DriverStatusView.as_view(), name="driver-status"),
    path("api/driver/position/", DriverPositionUpdateView.as_view(), name="driver-position"),
    path("api/driver/earnings/", DriverEarningsView.as_view(), name="driver-earnings"),
    path("api/driver/cashout/", DriverCashoutView.as_view(), name="driver-cashout"),
    path("api/driver/cashout/history/", DriverCashoutHistoryView.as_view(), name="driver-cashout-history"),
    path("api/driver/cashout/<int:request_id>/cancel/", DriverCashoutCancelView.as_view(), name="driver-cashout-cancel"),
    # Wave D-A COD cash hand-in (driver initiates, admin/owner confirms).
    path("api/driver/cash-handin/", DriverCashHandInView.as_view(), name="driver-cash-handin"),
    path("api/driver/cash-handin/<int:handin_id>/cancel/", DriverCashHandInCancelView.as_view(), name="driver-cash-handin-cancel"),
    path("api/driver/deliveries/", DriverDeliveriesView.as_view(), name="driver-deliveries"),
    path("api/driver/jobs/", DriverJobListView.as_view(), name="driver-jobs"),
    path("api/driver/jobs/<int:job_id>/accept/", DriverJobAcceptView.as_view(), name="driver-job-accept"),
    path("api/driver/jobs/<int:job_id>/decline/", DriverJobDeclineView.as_view(), name="driver-job-decline"),
    path("api/driver/jobs/<int:job_id>/status/", DriverJobStatusUpdateView.as_view(), name="driver-job-status"),
    # Wave D-B: release pre-pickup + contact-attempt evidence logging.
    path("api/driver/jobs/<int:job_id>/release/", DriverJobReleaseView.as_view(), name="driver-job-release"),
    path("api/driver/jobs/<int:job_id>/contact-attempt/", DriverJobContactAttemptView.as_view(), name="driver-job-contact-attempt"),
    # Wave D-D scale: destination filter, shifts, support/SOS + admin boards.
    path("api/driver/destination/", DriverDestinationView.as_view(), name="driver-destination"),
    path("api/driver/shifts/", DriverShiftsView.as_view(), name="driver-shifts"),
    path("api/driver/shifts/<int:shift_id>/", DriverShiftsView.as_view(), name="driver-shift-detail"),
    path("api/driver/support/", DriverSupportView.as_view(), name="driver-support"),
    path("api/admin/driver-shifts/", AdminDriverShiftsView.as_view(), name="admin-driver-shifts"),
    path("api/admin/driver-shifts/<int:shift_id>/", AdminDriverShiftsView.as_view(), name="admin-driver-shift-detail"),
    path("api/admin/driver-incidents/", AdminDriverIncidentsView.as_view(), name="admin-driver-incidents"),
    path("api/admin/driver-incidents/<int:incident_id>/action/", AdminDriverIncidentsView.as_view(), name="admin-driver-incident-action"),
    # ── Ride-hailing ──────────────────────────────────────────────────────────────
    path("api/rides/estimate/", RideEstimateView.as_view(), name="ride-estimate"),
    path("api/rides/", RideCreateView.as_view(), name="ride-create"),
    path("api/rides/active/", RideActiveView.as_view(), name="ride-active"),
    path("api/rides/history/", RideHistoryView.as_view(), name="ride-history"),
    path("api/track/<str:token>/", RecipientTrackView.as_view(), name="recipient-track"),
    path("api/rides/<int:ride_id>/cancel/", RideCancelView.as_view(), name="ride-cancel"),
    path("api/rides/<int:ride_id>/track-link/", RideTrackLinkView.as_view(), name="ride-track-link"),
    path("api/rides/<int:ride_id>/rate/", RideRateView.as_view(), name="ride-rate"),
    path("api/rides/<int:ride_id>/tip/", RideTipView.as_view(), name="ride-tip"),
    path("api/admin/rides/", AdminRideListView.as_view(), name="admin-ride-list"),
    path("api/driver/docs/", DriverDocUploadView.as_view(), name="driver-doc-upload"),
    path("api/driver/rides/", DriverRideListView.as_view(), name="driver-ride-list"),
    path("api/driver/rides/history/", DriverRideHistoryView.as_view(), name="driver-ride-history"),
    path("api/driver/rides/<int:ride_id>/accept/", DriverRideAcceptView.as_view(), name="driver-ride-accept"),
    path("api/driver/rides/<int:ride_id>/status/", DriverRideStatusView.as_view(), name="driver-ride-status"),
    path("api/driver/rides/<int:ride_id>/rate/", DriverRateRideView.as_view(), name="driver-ride-rate"),
    path("api/marketplace/track/<str:order_number>/", OrderTrackingView.as_view(), name="marketplace-track"),
    path("api/marketplace/track/<str:order_number>/rate/", DeliveryRatingView.as_view(), name="marketplace-track-rate"),
    path("api/marketplace/order/<str:order_number>/rate/", MarketplaceOrderRatingView.as_view(), name="marketplace-order-rate"),
    # ── R7b: TOTP MFA ────────────────────────────────────────────────────────────
    path("api/mfa/status/", MFAStatusView.as_view(), name="mfa-status"),
    path("api/mfa/setup/", MFASetupView.as_view(), name="mfa-setup"),
    path("api/mfa/confirm/", MFAConfirmView.as_view(), name="mfa-confirm"),
    path("api/mfa/verify/", MFAVerifyView.as_view(), name="mfa-verify"),
    path("api/mfa/disable/", MFADisableView.as_view(), name="mfa-disable"),
    path("api/lead-provision-preview/<int:lead_id>/", LeadProvisionPreviewView.as_view(), name="lead-provision-preview"),
    path("api/lead-resend-activation/<int:lead_id>/", LeadResendActivationView.as_view(), name="lead-resend-activation"),
    path("api/resend-activation/", SelfServiceResendActivationView.as_view(), name="self-service-resend-activation"),
    path("api/lead-onboarding-package/<int:lead_id>/", LeadOnboardingPackageView.as_view(), name="lead-onboarding-package"),
    path("api/admin-reservation-alerts/", AdminReservationAlertsView.as_view(), name="admin-reservation-alerts"),
    path("api/admin-plan-feature-flags/", AdminPlanFeatureFlagListView.as_view(), name="admin-plan-feature-flags"),
    path(
        "api/admin-plan-feature-flags/<str:plan_code>/",
        AdminPlanFeatureFlagUpdateView.as_view(),
        name="admin-plan-feature-flags-update",
    ),
    path("api/admin-tenants/", AdminTenantListView.as_view(), name="admin-tenants"),
    path("api/admin-tenants/<int:tenant_id>/lifecycle/", AdminTenantLifecycleView.as_view(), name="admin-tenant-lifecycle"),
    path("api/admin-tenants/<int:tenant_id>/delivery/", AdminTenantDeliveryView.as_view(), name="admin-tenant-delivery"),
    path("api/admin-tenants/<int:tenant_id>/timeline/", AdminTenantTimelineView.as_view(), name="admin-tenant-timeline"),
    path("api/admin/tenants/<int:tenant_id>/live-orders/", AdminTenantLiveOrdersView.as_view(), name="admin-tenant-live-orders"),
    path(
        "api/admin-tenants/<int:tenant_id>/settings-export/",
        AdminTenantSettingsExportView.as_view(),
        name="admin-tenant-settings-export",
    ),
    path(
        "api/admin-tenants/<int:tenant_id>/settings-import/",
        AdminTenantSettingsImportView.as_view(),
        name="admin-tenant-settings-import",
    ),
    path(
        "api/admin-tier-upgrade-requests/",
        AdminTierUpgradeRequestListView.as_view(),
        name="admin-tier-upgrade-requests",
    ),
    path(
        "api/admin-tier-upgrade-requests/<int:request_id>/decision/",
        AdminTierUpgradeRequestDecisionView.as_view(),
        name="admin-tier-upgrade-request-decision",
    ),
    path("api/", include(shared_api_router.urls)),
]


def build_v1_urlpatterns(urlpatterns, namespace="v1", app_name="api_v1"):
    """RISK API-1 — additive `/api/v1/` alias, zero behavior change.

    Given a fully-built `urlpatterns` list (tenant or public urlconf), return
    a single-item list containing a namespaced `include()` that mirrors every
    `api/...` entry in `urlpatterns` under `api/v1/...` instead — reusing the
    *exact same* view callables (and, for DRF router includes, the exact same
    cached `router.urls` list) as the legacy `api/...` patterns.

    This is a pure alias, not a second route table:
      - Nothing is hand-copied. Each v1 pattern is derived from the matching
        legacy pattern's `.callback` / `.default_args` / `.name`, so the two
        can never drift apart — add or change a route once, above, and both
        `api/...` and `api/v1/...` pick it up.
      - The v1 patterns are wrapped in `namespace="v1"` precisely so that
        existing `reverse("some-name")` / `{% url "some-name" %}` calls keep
        resolving to the legacy `/api/...` URL exactly as before (Django's
        `reverse()` prefers the un-namespaced match when a name is
        registered more than once). The v1 alias is reachable only via its
        `/api/v1/...` path, or explicitly via `reverse("v1:some-name")`.
      - Non-API entries (admin, sitemap, static/media, `app-manifest.json`,
        ...) are left untouched — they simply don't start with `api/` and
        are skipped below.
    """
    v1_only = []
    for p in urlpatterns:
        route = getattr(p.pattern, "_route", None)
        if route is None or not route.startswith("api/"):
            continue  # not an `api/` path (or not a path()-style pattern) — leave alone
        rest = route[len("api/"):]
        if isinstance(p, URLResolver):
            # A nested include (e.g. a DRF router) — reuse its resolved
            # url_patterns verbatim so v1 gets identical view callbacks.
            v1_only.append(path(rest, include(p.url_patterns)))
        else:
            v1_only.append(path(rest, p.callback, kwargs=p.default_args, name=p.name))
    if not v1_only:
        return []
    return [path("api/v1/", include((v1_only, app_name), namespace=namespace))]
