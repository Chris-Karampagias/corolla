from django.urls import path
from django.views.generic import RedirectView

from . import views, views_climate, views_locks, views_reminders, views_settings, views_stats, views_trips

urlpatterns = [
    path("", views.overview, name="home"),
    path("sync/", views.sync_now, name="sync"),
    # Trips and places
    path("trips/", views_trips.trip_list, name="trips"),
    path("trips/places/", views_trips.trip_places, name="trip-places"),
    path("trips/<int:pk>/", views_trips.trip_detail, name="trip"),
    path("trips/<int:pk>/route/", views_trips.trip_route, name="trip-route"),
    # Settings and account
    path("settings/", views_settings.settings_page, name="settings"),
    # Service records
    path("services/", views.services, name="services"),
    path("services/<int:pk>/", views.services, name="service-edit"),
    path("services/<int:pk>/delete/", views.service_delete, name="service-delete"),
    # Reminders, rules, recipients
    path("reminders/", views_reminders.reminders, name="reminders"),
    path("reminders/rules/new/", views_reminders.rule_edit, name="rule-new"),
    path("reminders/rules/<int:pk>/", views_reminders.rule_edit, name="rule-edit"),
    path("reminders/rules/<int:pk>/delete/", views_reminders.rule_delete, name="rule-delete"),
    path("reminders/recipients/", views_reminders.recipient_add, name="recipient-add"),
    path(
        "reminders/recipients/<int:pk>/toggle/",
        views_reminders.recipient_toggle,
        name="recipient-toggle",
    ),
    path(
        "reminders/recipients/<int:pk>/delete/",
        views_reminders.recipient_delete,
        name="recipient-delete",
    ),
    path("reminders/test-email/", views_reminders.test_email, name="test-email"),
    # Statistics
    path("stats/", views_stats.stats_index, name="stats"),
    path("stats/<int:year>/", views_stats.stats_year, name="stats-year"),
    path("stats/<int:year>/<int:month>/", views_stats.stats_month, name="stats-month"),
    # Remote control: doors and climate
    path("control/", views_climate.control, name="control"),
    path("control/doors/refresh/", views_locks.lock_refresh, name="lock-refresh"),
    path("control/doors/<str:command>/poll/", views_locks.lock_poll, name="lock-poll"),
    path("control/doors/<str:command>/", views_locks.lock_command, name="lock-command"),
    path("climate/", RedirectView.as_view(pattern_name="control"), name="climate"),
    path("climate/refresh/", views_climate.climate_refresh, name="climate-refresh"),
    path("climate/<str:command>/poll/", views_climate.climate_poll, name="climate-poll"),
    path(
        "climate/<str:command>/", views_climate.climate_command, name="climate-command"
    ),
]
