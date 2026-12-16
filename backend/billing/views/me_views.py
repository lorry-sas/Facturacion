"""Current user permissions endpoint."""
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from quoting.serializers import display_name


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        return Response({
            "id": user.pk,
            "name": display_name(user),
            "canActivate": user.has_perm("billing.activate_billing"),
            "canApprove": user.has_perm("billing.approve_preliquidation"),
        })
