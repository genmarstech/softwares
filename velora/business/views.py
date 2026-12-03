from django.db.models import Count, ProtectedError
import uuid

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from billing.permissions import HasWorkspaceAccess
from billing.services import check_can_add_business, check_can_add_staff

from .mixins import BusinessScopedMixin
from .models import Business, Service, BusinessStaff
from .serializers import BusinessSerializers, ServiceSerializer, BusinessStaffSerializer


class BusinessViewSets(viewsets.ModelViewSet):
    """The signed-in owner's businesses."""

    serializer_class = BusinessSerializers
    permission_classes = [IsAuthenticated, HasWorkspaceAccess]

    def get_queryset(self):
        return (
            Business.objects.filter(business_owner=self.request.user)
            .annotate(service_count=Count("services", distinct=True))
            .order_by('-created_at')
        )

    def _creation_request_id(self):
        raw = self.request.data.get('creation_request_id') or ''
        try:
            return uuid.UUID(str(raw))
        except ValueError:
            return None

    def _already_created(self, request_id):
        if request_id is None:
            return None
        return Business.objects.filter(
            business_owner=self.request.user, creation_request_id=request_id
        ).first()

    def create(self, request, *args, **kwargs):
        # A retry of an attempt that already went through (the browser gave up
        # waiting, but the server finished) gets that business back, not a
        # "you already have this business" error or a second copy.
        request_id = self._creation_request_id()
        existing = self._already_created(request_id)
        if existing is not None:
            return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)
        try:
            return super().create(request, *args, **kwargs)
        except IntegrityError:
            # Two attempts with the same id arrived together; the other one won.
            existing = self._already_created(request_id)
            if existing is None:
                raise
            return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)

    def perform_create(self, serializer):
        with transaction.atomic():
            # Counted under a lock, so two tabs pressing "Create" at once cannot both
            # slip in under the plan's limit.
            check_can_add_business(self.request.user)
            business = serializer.save(
                business_owner=self.request.user,
                creation_request_id=self._creation_request_id(),
            )
            # Every business starts with a booking policy and default opening hours,
            # so the availability engine has something to work with straight away.
            from bookings.services import ensure_business_defaults
            ensure_business_defaults(business)
            # Made by the setup steps (only they send a creation id): remember it, so
            # closing the tab now still reopens setup on the services step.
            if business.creation_request_id:
                from identity.onboarding import record_business_created
                record_business_created(self.request.user, business)


class ServicesViewSet(BusinessScopedMixin, viewsets.ModelViewSet):
    """Services of one business owned by the signed-in user.

    Customers see services through the public booking API instead, which only
    exposes what a booking page needs.
    """

    queryset = Service.objects.select_related('business').order_by('service_name')
    serializer_class = ServiceSerializer

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {'detail': 'This service has bookings, so it cannot be deleted. Hide it instead.'},
                status=status.HTTP_400_BAD_REQUEST,
            )


class BusinessStaffViewSet(BusinessScopedMixin, viewsets.ModelViewSet):

    queryset = BusinessStaff.objects.select_related('business').prefetch_related('skills').order_by('-created_at')
    serializer_class = BusinessStaffSerializer

    def perform_create(self, serializer):
        with transaction.atomic():
            check_can_add_staff(serializer.validated_data['business'])
            serializer.save()

    @action(detail=True, methods=['post'], url_path='reset-schedule-link')
    def reset_schedule_link(self, request, pk=None):
        """Give the staff member a new private link; the old one stops working."""
        member = self.get_object()
        member.schedule_token = uuid.uuid4()
        member.save(update_fields=['schedule_token', 'updated_at'])
        return Response(self.get_serializer(member).data)
