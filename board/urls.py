"""URLs of the web display."""

from django.urls import path

from . import views

app_name = 'board'

urlpatterns = [
    path('', views.IndexView.as_view(), name='index'),
    path('g/<int:discord_guild_id>/matches/<int:pk>/',
         views.MatchView.as_view(), name='match'),
    path('g/<int:discord_guild_id>/matches/<int:pk>/state/',
         views.MatchStateView.as_view(), name='match_state'),
    path('g/<int:discord_guild_id>/matches/<int:pk>/act/',
         views.MatchActView.as_view(), name='match_act'),
    path('g/<int:discord_guild_id>/matches/<int:pk>/undo/',
         views.MatchUndoView.as_view(), name='match_undo'),
    path('g/<int:discord_guild_id>/matches/<int:pk>/rewind/',
         views.MatchRewindView.as_view(), name='match_rewind'),
    path('g/<int:discord_guild_id>/matches/<int:pk>/pings/',
         views.MatchPingsView.as_view(), name='match_pings'),
]
