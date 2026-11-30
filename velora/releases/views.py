from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import catalog, services


class ReleasesView(APIView):
    """GET: the current version and every release's notes, for the public What's new page."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({
            'version': catalog.VERSION,
            'releases': [r.as_dict() for r in catalog.RELEASES],
        })


class WhatsNewView(APIView):
    """GET: announced releases this owner has not seen yet (newest first), and whether the
    welcome tour is still due (the workspace shows the tour instead of the notes when it is).
    POST {version}: the owner has read the notes up to that version.
    POST {welcomed: true}: the owner has finished or closed the welcome tour."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        unseen = services.whats_new(request.user)
        return Response({
            'version': catalog.VERSION,
            'welcome': services.needs_welcome(request.user),
            'releases': [r.as_dict() for r in unseen],
        })

    def post(self, request):
        if request.data.get('welcomed') is True:
            state = services.mark_welcomed(request.user)
            return Response({'seen_version': state.seen_version, 'welcomed': state.welcomed})
        version = str(request.data.get('version') or '')
        state = services.mark_seen(request.user, version)
        if state is None:
            return Response({'detail': 'Unknown version.', 'code': 'unknown_version'},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response({'seen_version': state.seen_version})


@method_decorator(csrf_exempt, name='dispatch')
class EmailPreferencesView(APIView):
    """The signed link in release emails.

    GET: whether update emails are on. POST {subscribed}: turn them on or off.
    A POST with no body (the List-Unsubscribe one-click from Gmail and others) turns them off.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'release_email_prefs'

    def _owner(self, token):
        return services.owner_from_token(token)

    def get(self, request, token):
        owner = self._owner(token)
        if owner is None:
            return Response({'detail': 'This link is not valid.', 'code': 'invalid_link'},
                            status=status.HTTP_404_NOT_FOUND)
        state = services.state_for(owner)
        return Response({'email': owner.email, 'subscribed': state.product_emails})

    def post(self, request, token):
        owner = self._owner(token)
        if owner is None:
            return Response({'detail': 'This link is not valid.', 'code': 'invalid_link'},
                            status=status.HTTP_404_NOT_FOUND)
        subscribed = request.data.get('subscribed', False) if hasattr(request.data, 'get') else False
        subscribed = subscribed is True or str(subscribed).lower() in ('1', 'true', 'yes')
        state = services.set_product_emails(owner, subscribed)
        return Response({'email': owner.email, 'subscribed': state.product_emails})
