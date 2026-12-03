"""Resume "Set up your business" where the owner left it.

GET    idn/api/onboarding/         -> {active, step, business, draft}
PUT    idn/api/onboarding/         <- {step, business, draft}; starts a new run after a finished one
POST   idn/api/onboarding/finish/  -> marks the run finished (they reached the dashboard)
DELETE idn/api/onboarding/         -> forget the run ("Start over")

The business itself is recorded here by the create-business view the moment it is
saved (record_business_created), so a tab closed straight after "Create business"
still comes back on the services step.
"""

import json

from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import OnboardingProgress

# A shrunk logo (512px) as a data URL is well under this; anything bigger is not a draft.
MAX_DRAFT_BYTES = 600 * 1024
DRAFT_KEYS = {'business', 'service', 'staff'}


def progress_for(user):
    progress, _ = OnboardingProgress.objects.get_or_create(user=user)
    return progress


def record_business_created(user, business):
    """Called when onboarding creates a business: the next step is services."""
    progress = progress_for(user)
    draft = dict(progress.draft or {})
    draft.pop('business', None)
    progress.business = business
    progress.step = max(progress.step, 2) if progress.completed_at is None else 2
    progress.draft = draft
    progress.completed_at = None
    progress.save()


def _payload(progress, request):
    from business.serializers import BusinessSerializers

    active = progress.active
    business = progress.business if active else None
    return {
        'active': active,
        'step': progress.step if business else 1,
        'business': BusinessSerializers(business, context={'request': request}).data if business else None,
        'draft': progress.draft if active else {},
        'updated_at': progress.updated_at,
    }


class OnboardingInputSerializer(serializers.Serializer):
    step = serializers.IntegerField(min_value=1, max_value=OnboardingProgress.STEPS)
    business = serializers.IntegerField(required=False, allow_null=True)
    draft = serializers.DictField(required=False)

    def validate_business(self, value):
        if value is None:
            return None
        from business.models import Business

        business = Business.objects.filter(pk=value, business_owner=self.context['request'].user).first()
        if business is None:
            raise serializers.ValidationError('This business is not yours.')
        return business

    def validate_draft(self, value):
        value = {k: v for k, v in value.items() if k in DRAFT_KEYS and isinstance(v, dict)}
        if len(json.dumps(value)) > MAX_DRAFT_BYTES:
            raise serializers.ValidationError('This draft is too large to save.')
        return value

    def validate(self, attrs):
        if attrs['step'] > 1 and not attrs.get('business'):
            raise serializers.ValidationError({'business': ['Create the business before moving past step 1.']})
        return attrs


class OnboardingProgressView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        progress = OnboardingProgress.objects.filter(user=request.user).select_related('business').first()
        if progress is None:
            return Response({'active': False, 'step': 1, 'business': None, 'draft': {}, 'updated_at': None})
        return Response(_payload(progress, request))

    def put(self, request):
        data = OnboardingInputSerializer(data=request.data, context={'request': request})
        data.is_valid(raise_exception=True)
        progress = progress_for(request.user)
        progress.step = data.validated_data['step']
        progress.business = data.validated_data.get('business')
        progress.draft = data.validated_data.get('draft', {})
        progress.completed_at = None
        progress.save()
        return Response(_payload(progress, request))

    def delete(self, request):
        OnboardingProgress.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class OnboardingFinishView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        progress = progress_for(request.user)
        progress.completed_at = timezone.now()
        progress.draft = {}
        progress.save()
        return Response(_payload(progress, request))
