from django.urls import path

from . import tenancy

urlpatterns = [
    path('', tenancy.MyHomeView.as_view(), name='my_home'),
    path('invite/<int:pk>/<str:token>/', tenancy.InvitationView.as_view(), name='tenancy_invite'),
]
