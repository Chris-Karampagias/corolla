from django.apps import AppConfig


class GarageConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "garage"
    verbose_name = "Αυτοκίνητο"

    def ready(self):
        from . import signals  # noqa: F401
