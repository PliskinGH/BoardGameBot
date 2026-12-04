"""URLs of the Discord login."""

from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = 'core'

urlpatterns = [
    path('', views.HomeView.as_view(), name='home'),
    path('matches/', views.MatchListView.as_view(), name='matches'),
    path('login/', views.LoginView.as_view(), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('discord/connect/', views.DiscordConnectView.as_view(),
         name='discord_connect'),
    path('discord/callback/', views.DiscordCallbackView.as_view(),
         name='discord_callback'),
    path('g/<int:discord_guild_id>/settings/',
         views.GuildSettingsView.as_view(), name='guild_settings'),
    path('g/<int:discord_guild_id>/settings/channel/',
         views.GuildChannelSettingView.as_view(),
         name='guild_setting_channel'),
    path('g/<int:discord_guild_id>/settings/ping/',
         views.GuildPingSettingView.as_view(),
         name='guild_setting_ping'),
    path('g/<int:discord_guild_id>/settings/thread/',
         views.GuildThreadSettingView.as_view(),
         name='guild_setting_thread'),
    path('g/<int:discord_guild_id>/settings/public/',
         views.GuildPublicSettingView.as_view(),
         name='guild_setting_public'),
    path('g/<int:discord_guild_id>/settings/games/',
         views.GuildGameSelectionView.as_view(),
         name='guild_setting_games'),
    path('g/<int:discord_guild_id>/settings/games/<slug:slug>/',
         views.GuildGameSettingsView.as_view(),
         name='guild_game_settings'),
    path('g/<int:discord_guild_id>/settings/games/<slug:slug>/channel/',
         views.GuildGameChannelSettingView.as_view(),
         name='guild_game_setting_channel'),
    path('g/<int:discord_guild_id>/settings/games/<slug:slug>/ping/',
         views.GuildGamePingSettingView.as_view(),
         name='guild_game_setting_ping'),
    path('g/<int:discord_guild_id>/settings/games/<slug:slug>/thread/',
         views.GuildGameThreadSettingView.as_view(),
         name='guild_game_setting_thread'),
    path('g/<int:discord_guild_id>/settings/games/<slug:slug>/public/',
         views.GuildGamePublicSettingView.as_view(),
         name='guild_game_setting_public'),
    path('g/<int:discord_guild_id>/settings/games/<slug:slug>/reset/',
         views.GuildGameResetView.as_view(),
         name='guild_game_setting_reset'),
]
