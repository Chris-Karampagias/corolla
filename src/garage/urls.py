from django.urls import path
from django.views.generic import RedirectView

from . import (
    views,
    views_climate,
    views_commands,
    views_reminders,
    views_services,
    views_settings,
    views_stats,
    views_assistant,
    views_notices,
    views_documents,
    views_search,
    views_trips,
)

urlpatterns = [
    path("", views.overview, name="home"),
    path("sync/", views.sync_now, name="sync"),
    path("search/", views_search.search, name="search"),
    path("search/related/", views_search.related, name="search-related"),
    path("assistant/", views_assistant.page, name="assistant"),
    path("assistant/ask/", views_assistant.ask, name="assistant-ask"),
    path("assistant/clear/", views_assistant.clear, name="assistant-clear"),
    path("assistant/turn/<int:pk>/", views_assistant.turn, name="assistant-turn"),
    path("notices/", views_notices.notices, name="notices"),
    path("notices/dismiss/", views_notices.dismiss, name="notices-dismiss"),
    # Trips and places
    path("trips/", views_trips.trip_list, name="trips"),
    path("trips/places/", views_trips.trip_places, name="trip-places"),
    path("trips/recent/", views_trips.trip_recent, name="trip-recent"),
    path("trips/saved/new/", views_trips.saved_place_new, name="saved-place-new"),
    path("trips/saved/<int:pk>/edit/", views_trips.saved_place_edit, name="saved-place-edit"),
    path("trips/saved/<int:pk>/delete/", views_trips.saved_place_delete, name="saved-place-delete"),
    path("trips/<int:pk>/", views_trips.trip_detail, name="trip"),
    path("trips/<int:pk>/route/", views_trips.trip_route, name="trip-route"),
    # Settings and account
    path("settings/", views_settings.settings_page, name="settings"),
    # Service records
    path("services/", views_services.services, name="services"),
    path("services/planned/", views_services.services_planned, name="services-planned"),
    path("services/history/", views_services.services_history, name="services-history"),
    path("services/new/", views_services.service_edit, name="service-new"),
    path("services/<int:pk>/", views_services.service_detail, name="service-detail"),
    path("services/<int:pk>/edit/", views_services.service_edit, name="service-edit"),
    path("services/<int:pk>/delete/", views_services.service_delete, name="service-delete"),
    path("documents/", views_documents.documents, name="documents"),
    path("documents/insurance/", views_documents.documents_insurance, name="documents-insurance"),
    path("documents/registration/", views_documents.documents_registration, name="documents-registration"),
    path("documents/<int:pk>/", views_documents.document_detail, name="document-detail"),
    path("documents/<int:pk>/file/", views_services.document_file, name="document-file"),
    path("documents/<int:pk>/delete/", views_services.document_delete, name="document-delete"),
    # Reminders, rules, recipients
    path("reminders/", views_reminders.reminders, name="reminders"),
    path("reminders/rules/new/", views_reminders.rule_edit, name="rule-new"),
    path("reminders/rules/<int:pk>/", views_reminders.rule_edit, name="rule-edit"),
    path("reminders/rules/<int:pk>/delete/", views_reminders.rule_delete, name="rule-delete"),
    # Reminder email recipients (on the settings page)
    path("settings/recipients/", views_settings.recipient_add, name="recipient-add"),
    path(
        "settings/recipients/<int:pk>/toggle/",
        views_settings.recipient_toggle,
        name="recipient-toggle",
    ),
    path(
        "settings/recipients/<int:pk>/delete/",
        views_settings.recipient_delete,
        name="recipient-delete",
    ),
    path("settings/test-email/", views_settings.test_email, name="test-email"),
    # Statistics
    path("stats/", views_stats.stats_index, name="stats"),
    path("stats/all/", views_stats.stats_all, name="stats-all"),
    path("stats/<int:year>/", views_stats.stats_year, name="stats-year"),
    path("stats/<int:year>/<int:month>/", views_stats.stats_month, name="stats-month"),
    # Remote control: doors and climate
    path("control/", views_climate.control, name="control"),
    path("control/command/<str:command>/", views_commands.command_send, name="command-send"),
    path("control/command/<str:command>/poll/", views_commands.command_poll, name="command-poll"),
    path("control/<str:name>/refresh/", views_commands.panel_refresh, name="panel-refresh"),
    path("climate/", RedirectView.as_view(pattern_name="control"), name="climate"),
    path("climate/refresh/", views_climate.climate_refresh, name="climate-refresh"),
    path("climate/<str:command>/poll/", views_climate.climate_poll, name="climate-poll"),
    path(
        "climate/<str:command>/", views_climate.climate_command, name="climate-command"
    ),
]
