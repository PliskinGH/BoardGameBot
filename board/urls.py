"""URLs of the web display."""

from django.urls import path

from . import views

app_name = 'board'

urlpatterns = [
    path('matches/import/', views.MatchImportView.as_view(),
         name='match_import'),
    path('matches/replays/', views.MatchReplayListView.as_view(),
         name='replay_list'),
    path('matches/<int:pk>/', views.MatchView.as_view(), name='match'),
    path('matches/<int:pk>/state/', views.MatchStateView.as_view(),
         name='match_state'),
    path('matches/<int:pk>/act/', views.MatchActView.as_view(),
         name='match_act'),
    path('matches/<int:pk>/undo/', views.MatchUndoView.as_view(),
         name='match_undo'),
    path('matches/<int:pk>/redo/', views.MatchRedoView.as_view(),
         name='match_redo'),
    path('matches/<int:pk>/rewind/', views.MatchRewindView.as_view(),
         name='match_rewind'),
    path('matches/<int:pk>/pings/', views.MatchPingsView.as_view(),
         name='match_pings'),
    path('matches/<int:pk>/replay/', views.MatchReplayView.as_view(),
         name='match_replay'),
    path('matches/<int:pk>/replay/state/',
         views.MatchReplayStateView.as_view(), name='match_replay_state'),
    path('matches/<int:pk>/export/', views.MatchExportView.as_view(),
         name='match_export'),
    path('matches/<int:pk>/debug/', views.MatchDebugView.as_view(),
         name='match_debug'),
    path('matches/<int:pk>/fork/', views.MatchForkView.as_view(),
         name='match_fork'),
]
