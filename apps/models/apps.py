from django.apps import AppConfig


class ModelsConfig(AppConfig):
    name = "apps.models"
    label = "models"
    verbose_name = "model providers"
    default_auto_field = "django.db.models.BigAutoField"
