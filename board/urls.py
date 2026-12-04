"""URLs of the web display."""

from django.urls import path

from . import views

app_name = 'board'

urlpatterns = [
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
]
