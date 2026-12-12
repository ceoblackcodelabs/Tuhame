from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .forms import ACCOUNT_TYPES

User = get_user_model()


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class AccountTypeTests(TestCase):
    def test_bnb_link_preselects_bnb_host(self):
        response = self.client.get(reverse('register') + '?type=bnb')
        self.assertEqual(response.context['form'].initial['role'], 'bnb')

    def test_hosts_and_managers_are_listers(self):
        self.assertEqual(ACCOUNT_TYPES['bnb'], ('owner', 'bnb'))
        self.assertEqual(ACCOUNT_TYPES['manager'], ('owner', 'manager'))

    def test_hunter_cannot_publish(self):
        self.client.force_login(User.objects.create_user('hunter', password='x'))
        response = self.client.get(reverse('add_property'))
        self.assertRedirects(response, reverse('become_lister'), fetch_redirect_response=False)
