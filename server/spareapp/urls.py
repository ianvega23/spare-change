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
    path("bank/", views.bank_page, name="bank"),
    path("connect/bank/link-token", views.bank_link_token, name="bank_link_token"),
    path("connect/bank/exchange", views.bank_exchange, name="bank_exchange"),
    path("bank/sync", views.bank_sync, name="bank_sync"),
    path("bank/unlink", views.bank_unlink, name="bank_unlink"),
    path("buy/", views.buy_page, name="buy"),
    path("buy/run", views.buy_run, name="buy_run"),
    path("buy/pause", views.buy_pause, name="buy_pause"),
    path("buy/live", views.buy_live, name="buy_live"),
    re_path(r"^(?P<name>(?:tokens|styles)\.css|fonts/[A-Za-z0-9.-]{1,40}|icons/[a-z]{1,20}\.svg|bank\.js)$", views.asset, name="asset"),
]
