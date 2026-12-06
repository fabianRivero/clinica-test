from django.urls import path

from config.public_api_views import (
    public_approve_verification_link,
    public_reject_verification_link,
    public_verification_link,
)

urlpatterns = [
    path(
        "verificacion/<str:token>/",
        public_verification_link,
        name="public-verification-link",
    ),
    path(
        "verificacion/<str:token>/aprobar/",
        public_approve_verification_link,
        name="public-verification-link-approve",
    ),
    path(
        "verificacion/<str:token>/rechazar/",
        public_reject_verification_link,
        name="public-verification-link-reject",
    ),
]
