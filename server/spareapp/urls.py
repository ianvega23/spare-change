from django.urls import path, re_path

from web import views

urlpatterns = [
    path("", views.home, name="home"),
    path("signin/", views.signin, name="signin"),
    path("signout/", views.signout, name="signout"),
    path("healthz", views.health, name="health"),
    path("account/", views.account, name="account"),
    path("connect/alpaca/", views.alpaca_connect, name="alpaca_connect"),
    path("connect/alpaca/callback", views.alpaca_callback, name="alpaca_callback"),
    path("connect/alpaca/disconnect", views.alpaca_disconnect, name="alpaca_disconnect"),
    re_path(r"^(?P<name>(?:tokens|styles)\.css|fonts/[A-Za-z0-9.-]{1,40}|icons/[a-z]{1,20}\.svg)$", views.asset, name="asset"),
]
