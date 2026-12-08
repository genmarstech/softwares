from django.apps import AppConfig


class OpsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'ops'
    verbose_name = 'Velora operations'

    def ready(self):
        # Activity log: model changes, sign-ins and failed sign-ins are recorded from signals.
        from . import audit  # noqa: F401
        audit.connect()
