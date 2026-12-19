from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("products", views.ProductViewSet)
router.register("movements", views.MovementViewSet)
router.register("parties", views.PartyViewSet)
router.register("debts", views.DebtViewSet)
router.register("users", views.UserViewSet)

urlpatterns = [
    path("auth/login/", views.login),
    path("auth/telegram/", views.telegram_login),
    path("auth/telegram-register/", views.telegram_register),
    path("auth/bot/", views.bot_info),
    path("auth/me/", views.me),
    path("auth/logout/", views.logout),
    path("auth/change-password/", views.change_password),
    path("auth/telegram-code/", views.telegram_code),
    path("auth/telegram-unlink/", views.telegram_unlink),
    path("sales/", views.SaleView.as_view()),
    path("stock-in/", views.StockInView.as_view()),
    path("reports/", views.ReportView.as_view()),
    path("reminders/run/", views.RemindersRunView.as_view()),
] + router.urls
