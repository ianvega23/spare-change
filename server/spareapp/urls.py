from django.urls import path, re_path

from web import views

urlpatterns = [
    path("", views.home, name="home"),
    path("signin/", views.signin, name="signin"),
    path("signout/", views.signout, name="signout"),
    path("healthz", views.health, name="health"),
    re_path(r"^(?P<name>(?:tokens|styles)\.css|fonts/[A-Za-z0-9.-]{1,40}|icons/[a-z]{1,20}\.svg)$", views.asset, name="asset"),
]
