from rest_framework.permissions import BasePermission


class CanActivate(BasePermission):
    message = "Solo quien administra la facturación puede iniciar la facturación de un cliente."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.has_perm("billing.activate_billing"))


class CanApprove(BasePermission):
    message = "Solo Finanzas puede aprobar, devolver o reabrir preliquidaciones."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.has_perm("billing.approve_preliquidation"))
