"""
End to end: a new owner signs up, lists a property with photos, adds a
tenant, the tenant signs up, accepts, sees their bills and ID and pays.
Plus the attacks that must not work (payments, IDs, uploads, tampering).
"""
import io
import json
import re
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from clients.models import Bill, Payment, Tenancy
from clients.tests import TEST_STORAGES, TestCase, make_property, make_user
from home.models import ViewingSchedule
from properties.models import Property
from subscriptions import mpesa
from subscriptions.models import Offer, OfferClaim, OwnerSubscription, SubscriptionPayment, SubscriptionPlan
from users.models import Profile

User = get_user_model()
PASSWORD = 'Str0ng!pass99'

SETTINGS = dict(STORAGES=TEST_STORAGES, ALLOWED_HOSTS=['*'], SECURE_SSL_REDIRECT=False,
                FORMGUARD_ENABLED=False, RATELIMIT_ENABLED=False,
                EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')


def photo(name='p.jpg'):
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), (15, 81, 50)).save(buffer, 'JPEG')
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/jpeg')


def signup_data(username, account, **extra):
    data = {'username': username, 'email': f'{username}@example.com', 'first_name': username.title(),
            'last_name': 'Test', 'password': PASSWORD, 'confirm_password': PASSWORD,
            'phone_number': '0712345678', 'city': 'Nakuru', 'role': account, 'agree_terms': 'on'}
    data.update(extra)
    return data


@override_settings(**SETTINGS)
class OwnerToTenantJourneyTests(TestCase):
    def setUp(self):
        import tempfile
        self.media = tempfile.TemporaryDirectory()
        self.override = override_settings(MEDIA_ROOT=self.media.name)
        self.override.enable()
        # run notification emails inline
        patcher = mock.patch('Tuhame.email_utils.threading.Thread.start', lambda thread: thread.run())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.media.cleanup)
        self.addCleanup(self.override.disable)

    def list_a_property(self):
        """The shortest form: type of listing, price, town, photos."""
        data = {
            'listing_type': 'rent', 'property_type': 'residential', 'price': '12000', 'city': 'Nakuru',
            'bedrooms': '2', 'bathrooms': '1', 'photos': [photo('a.jpg'), photo('b.jpg')],
            'images-TOTAL_FORMS': '0', 'images-INITIAL_FORMS': '0',
        }
        return self.client.post(reverse('add_property'), data)

    def test_whole_journey(self):
        # 1. a new owner registers and lands on "add property"
        r = self.client.post(reverse('register'), signup_data('mzee', 'owner'))
        self.assertRedirects(r, reverse('add_property'), fetch_redirect_response=False)
        owner = User.objects.get(username='mzee')
        self.assertEqual(owner.profile.role, 'owner')
        self.assertEqual(self.client.get(reverse('add_property')).status_code, 200)

        # 2. lists a property with almost nothing typed
        r = self.list_a_property()
        errors = r.context['form'].errors if r.status_code == 200 else None
        self.assertEqual(r.status_code, 302, errors)
        home = Property.objects.get(owner=owner)
        self.assertTrue(home.title and home.description and home.address)
        self.assertTrue(home.main_image)
        self.assertEqual(self.client.get(reverse('home:about_property', args=[home.slug])).status_code, 200)
        page = self.client.get(reverse('home:owner_portfolio', args=['mzee']))
        self.assertContains(page, home.title)
        self.assertNotContains(page, 'mzee@example.com')     # account email stays private
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)

        # 3. adds a tenant; billing waits for the tenant to accept
        mail.outbox.clear()
        today = timezone.localdate()
        r = self.client.post(reverse('tenant_add'), {
            'property': home.pk, 'full_name': 'Asha Njeri', 'email': 'Asha@Example.com', 'unit': 'B2',
            'monthly_rent': '12000', 'rent_due_day': min(today.day, 28), 'start_date': today.isoformat()})
        self.assertRedirects(r, reverse('tenant_list'))
        tenancy = Tenancy.objects.get()
        self.assertEqual((tenancy.status, tenancy.number), ('invited', None))
        self.assertFalse(Bill.objects.exists())
        self.assertIn(tenancy.invite_token, mail.outbox[0].body + str(mail.outbox[0].alternatives))
        owner_client = self.client

        # 4. the tenant signs up from the invitation and accepts
        tenant_client = self.client_class()
        invite = reverse('tenancy_invite', args=[tenancy.pk, tenancy.invite_token])
        self.assertContains(tenant_client.get(invite), 'Create my account')
        form = tenant_client.get(reverse('register'), {'next': invite}).context['form']
        self.assertEqual(form['email'].value(), 'asha@example.com')
        r = tenant_client.post(reverse('register'), signup_data('asha', 'hunter', next=invite))
        self.assertRedirects(r, invite, fetch_redirect_response=False)
        tenant = User.objects.get(username='asha')
        self.assertFalse(tenant.profile.has_digital_id())
        self.assertNotContains(tenant_client.get(reverse('my_profile')), 'data:image/png;base64')
        tenant_client.post(invite, {'decision': 'accept'})
        tenancy.refresh_from_db()
        self.assertEqual((tenancy.status, tenancy.tenant), ('active', tenant))
        self.assertRegex(tenancy.number, r'^TN-\d{6}$')

        # 5. tenant page: number, ID, the bill
        r = tenant_client.get(reverse('my_home'))
        self.assertContains(r, tenancy.number)
        self.assertContains(r, 'data:image/png;base64')
        bill = Bill.objects.get(user=tenant)
        self.assertEqual(bill.amount, Decimal('12000'))
        self.assertRedirects(tenant_client.get(reverse('dashboard')), reverse('become_lister'),
                             fetch_redirect_response=False)

        # 6. pays by M-Pesa, owner confirms
        mail.outbox.clear()
        pay = reverse('tenant_bill_pay', args=[bill.pk])
        bad = tenant_client.post(pay, {'payment_method': 'mpesa', 'transaction_id': 'nonsense'})
        self.assertEqual(bad.status_code, 200)
        tenant_client.post(pay, {'payment_method': 'mpesa', 'transaction_id': 'qk7x8y9z1a'})
        bill.refresh_from_db()
        self.assertEqual(bill.status, 'processing')
        self.assertEqual(mail.outbox[0].to, ['mzee@example.com'])
        self.assertContains(owner_client.get(reverse('tenant_list')), 'QK7X8Y9Z1A')
        owner_client.post(reverse('bill_mark_paid', args=[bill.pk]), {'next': 'tenants'})
        bill.refresh_from_db()
        self.assertEqual(bill.status, 'paid')
        self.assertEqual(Payment.objects.get().payment_status, 'completed')

        # 7. move out: history stays, the ID goes
        owner_client.post(reverse('tenant_remove', args=[tenancy.pk]))
        self.assertFalse(User.objects.get(pk=tenant.pk).profile.has_digital_id())
        self.assertContains(tenant_client.get(reverse('my_home')), 'Rent')

    def test_existing_account_becomes_a_lister_in_one_click(self):
        user = make_user('buyer')
        self.client.force_login(user)
        self.assertRedirects(self.client.get(reverse('add_property')), reverse('become_lister'))
        r = self.client.post(reverse('become_lister'), {'type': 'bnb'})
        self.assertRedirects(r, reverse('add_property'), fetch_redirect_response=False)
        profile = Profile.objects.get(user=user)
        self.assertEqual((profile.role, profile.host_type, profile.is_verified_owner), ('owner', 'bnb', False))
        dashboard = self.client.get(reverse('dashboard'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotContains(dashboard, reverse('tenant_list'))   # BnB hosts see no rent tools

    def test_register_next_cannot_leave_the_site(self):
        r = self.client.post(reverse('register'), signup_data('eve', 'hunter', next='https://evil.example/x'))
        self.assertNotIn('evil.example', r.get('Location', ''))


@override_settings(**SETTINGS)
class AccessControlTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner1', 'owner', verified_owner=True)
        self.stranger = make_user('stranger', 'owner', verified_owner=True)
        self.tenant = make_user('tenant1')
        self.home = make_property(self.owner, 'Block A')
        self.tenancy = Tenancy.objects.create(
            property=self.home, email=self.tenant.email, full_name='T One', monthly_rent=1000,
            created_by=self.owner)

    def test_link_only_invitation_for_whatsapp(self):
        self.client.force_login(self.owner)
        today = timezone.localdate()
        self.client.post(reverse('tenant_add'), {
            'property': self.home.pk, 'full_name': 'Wa Tenant', 'phone': '0712 000 111', 'monthly_rent': '900',
            'rent_due_day': '5', 'start_date': today.isoformat()})
        tenancy = Tenancy.objects.get(full_name='Wa Tenant')
        self.assertEqual(tenancy.email, '')
        self.assertContains(self.client.get(reverse('tenant_list')), 'https://wa.me/254712000111?text=')
        link = reverse('tenancy_invite', args=[tenancy.pk, tenancy.invite_token])
        visitor = self.client_class()
        self.assertContains(visitor.get(link), 'Create my account')
        self.assertIn('login', visitor.post(link, {'decision': 'accept'})['Location'])
        r = visitor.post(reverse('register'), signup_data('watenant', 'hunter', next=link))
        self.assertRedirects(r, link, fetch_redirect_response=False)
        visitor.post(link, {'decision': 'accept'})
        tenancy.refresh_from_db()
        self.assertEqual((tenancy.status, tenancy.tenant.username), ('active', 'watenant'))
        # once used, the link gives nobody else the home
        self.client.force_login(make_user('latecomer'))
        self.client.post(link, {'decision': 'accept'})
        tenancy.refresh_from_db()
        self.assertEqual(tenancy.tenant.username, 'watenant')

    def invite(self, token=None):
        return reverse('tenancy_invite', args=[self.tenancy.pk, token or self.tenancy.invite_token])

    def test_invitation_needs_the_secret_link_and_the_invited_email(self):
        self.client.force_login(self.stranger)
        self.client.post(self.invite(), {'decision': 'accept'})
        self.client.force_login(self.tenant)
        self.assertEqual(self.client.post(self.invite('0' * 40), {'decision': 'accept'}).status_code, 404)
        self.tenancy.refresh_from_db()
        self.assertEqual(self.tenancy.status, 'invited')

    def test_inviting_someone_reveals_nothing_about_them(self):
        Profile.objects.filter(user=self.tenant).update(phone_number='0799111222', address='Secret Lane 9')
        self.client.force_login(self.owner)
        html = self.client.get(reverse('tenant_list')).content.decode()
        self.assertNotIn('0799111222', html)
        self.assertNotIn('Secret Lane', html)

    def test_public_urls_leak_no_personal_details(self):
        Profile.objects.filter(user=self.tenant).update(
            phone_number='0799111222', address='Secret Lane 9', emergency_contact_name='Mama Secret')
        self.assertEqual(self.client.get(reverse('public_profile', args=['tenant1'])).status_code, 404)
        token = Profile.objects.get(user=self.tenant).qr_code_token
        url = reverse('public_profile_by_token', args=[token])
        self.assertNotIn(b'0799111222', self.client.get(url).content)   # no ID without a tenancy
        self.tenancy.accept(self.tenant)
        card = self.client.get(url)
        self.assertNotIn(b'Secret', card.content)                       # strangers see the card only
        self.assertIn('no-store', card['Cache-Control'])

    def test_old_qr_link_dies_when_regenerated(self):
        self.tenancy.accept(self.tenant)
        old = Profile.objects.get(user=self.tenant).qr_code_token
        self.client.force_login(self.tenant)
        self.assertEqual(self.client.get(reverse('regenerate_qr')).status_code, 405)
        self.client.post(reverse('regenerate_qr'))
        self.assertEqual(self.client.get(reverse('public_profile_by_token', args=[old])).status_code, 404)

    def test_other_accounts_cannot_touch_my_tenants_or_bills(self):
        self.tenancy.accept(self.tenant)
        bill = Bill.objects.get()
        Bill.objects.filter(pk=bill.pk).update(status='processing')
        self.client.force_login(self.stranger)
        for name, pk in (('tenant_remove', self.tenancy.pk), ('bill_reject_payment', bill.pk),
                         ('tenant_bill_pay', bill.pk)):
            self.assertEqual(self.client.post(reverse(name, args=[pk])).status_code, 404, name)
        self.assertEqual(self.client.post(reverse('bill_mark_paid', args=[bill.pk])).status_code, 403)
        self.client.force_login(self.tenant)
        self.assertNotEqual(self.client.post(reverse('bill_mark_paid', args=[bill.pk])).status_code, 200)
        bill.refresh_from_db()
        self.assertEqual(bill.status, 'processing')

    def test_viewing_request_cannot_confirm_itself(self):
        visitor = make_user('visitor')
        self.client.force_login(visitor)
        self.client.post(reverse('home:about_property', args=[self.home.slug]), {
            'preferred_date': (timezone.localdate() + timezone.timedelta(days=3)).isoformat(),
            'preferred_time': 'morning', 'full_name': 'V', 'email': 'v@example.com', 'phone_number': '0712000000',
            'status': 'confirmed', 'notes': 'x'})
        viewing = ViewingSchedule.objects.get()
        self.assertEqual(viewing.status, 'pending')
        r = self.client.post(reverse('viewing_edit', args=[viewing.pk]), {'status': 'confirmed'})
        self.assertIn(r.status_code, (302, 403, 404))
        viewing.refresh_from_db()
        self.assertEqual(viewing.status, 'pending')

    def test_fake_uploads_are_refused(self):
        from django.core.exceptions import ValidationError
        from Tuhame.upload_validators import validate_property_image
        evil = SimpleUploadedFile('x.jpg', b'<script>alert(1)</script>', content_type='image/jpeg')
        with self.assertRaises(ValidationError):
            validate_property_image(evil)
        validate_property_image(photo())

    def test_bad_property_id_is_refused_not_a_crash(self):
        self.client.force_login(self.tenant)
        self.assertEqual(self.client.get('/api/check-saved/?property_id=prop-61').status_code, 400)
        r = self.client.post('/api/save-property/', '{"property_id": "fav-1"}', content_type='application/json')
        self.assertEqual(r.status_code, 400)

    def test_private_pages_are_not_indexed(self):
        self.assertIn('noindex', self.client.get('/my-home/')['X-Robots-Tag'])
        self.assertNotIn('X-Robots-Tag', self.client.get('/'))


@override_settings(**SETTINGS)
class MpesaSecurityTests(TestCase):
    def setUp(self):
        self.user = make_user('payer', 'owner')
        self.plan = SubscriptionPlan.objects.filter(billing_period='monthly').first() \
            or SubscriptionPlan.objects.create(name='M', slug='m', billing_period='monthly', price=1000)
        self.client.force_login(self.user)

    def payment(self, **extra):
        values = dict(user=self.user, plan=self.plan, amount=self.plan.price, phone_number='254712345678',
                      checkout_request_id='ws_CO_1', merchant_request_id='m1')
        values.update(extra)
        return SubscriptionPayment.objects.create(**values)

    def callback(self, payment, code=0, amount=None, checkout='ws_CO_1', token=None, receipt='QK1234ABCD'):
        stk = {'CheckoutRequestID': checkout, 'ResultCode': code, 'ResultDesc': 'd'}
        if code == 0:
            stk['CallbackMetadata'] = {'Item': [
                {'Name': 'Amount', 'Value': float(payment.amount) if amount is None else amount},
                {'Name': 'MpesaReceiptNumber', 'Value': receipt}]}
        url = reverse('subscriptions:subscription_callback',
                      args=[payment.pk, token or mpesa.callback_token(payment.pk)])
        return self.client_class(enforce_csrf_checks=True).post(
            url, json.dumps({'Body': {'stkCallback': stk}}), content_type='application/json')

    def safaricom_says(self, code):
        verdict = None if code is None else (code, 'd', {'ResultCode': str(code)})
        return mock.patch('subscriptions.mpesa._ask_safaricom', return_value=verdict)

    def status(self, payment):
        payment.refresh_from_db()
        return payment.status

    def test_forged_callbacks_are_refused(self):
        p = self.payment()
        with self.safaricom_says(0):
            self.assertEqual(self.callback(p, token='0' * 40).status_code, 403)
            other = self.payment(checkout_request_id='ws_CO_2')
            self.assertEqual(self.callback(p, token=mpesa.callback_token(other.pk)).status_code, 403)
            self.callback(p, checkout='ws_CO_999')
            self.callback(p, amount=1)
        self.assertEqual(self.status(p), 'pending')
        self.assertFalse(OwnerSubscription.objects.filter(user=self.user, expires_at__isnull=False).exists())

    def test_success_needs_safaricom_to_agree(self):
        p = self.payment()
        with self.safaricom_says(None):
            self.callback(p)
        self.assertEqual(self.status(p), 'pending')
        with self.safaricom_says(1032):
            self.callback(p)
        self.assertEqual(self.status(p), 'cancelled')

    def test_confirmed_payment_activates_once(self):
        p = self.payment()
        with self.safaricom_says(0):
            self.callback(p)
            first = OwnerSubscription.objects.get(user=self.user).expires_at
            self.callback(p)
            self.callback(p, code=1)
        self.assertEqual(self.status(p), 'completed')
        self.assertEqual(p.mpesa_receipt_number, 'QK1234ABCD')
        self.assertEqual(OwnerSubscription.objects.get(user=self.user).expires_at, first)

    def test_query_success_without_receipt_counts(self):
        p = self.payment()
        with self.safaricom_says(0):
            self.assertEqual(mpesa.query_stk_status(p), 'completed')

    def test_still_processing_is_not_a_failure(self):
        p = self.payment()
        response = mock.Mock(status_code=200, text='', **{'json.return_value': {'ResultCode': '4999'}})
        with mock.patch('subscriptions.mpesa.get_access_token', return_value='t'), \
                mock.patch('subscriptions.mpesa.config', side_effect=lambda k, default='': '123'), \
                mock.patch('subscriptions.mpesa.requests.post', return_value=response):
            self.assertEqual(mpesa.query_stk_status(p), 'pending')

    def test_price_is_ours_and_one_prompt_at_a_time(self):
        url = reverse('subscriptions:subscribe_initiate', args=[self.plan.pk])
        with mock.patch('subscriptions.views.initiate_subscription_stk_push', return_value=True):
            body = json.dumps({'phone_number': '0712345678', 'amount': 1})
            self.assertEqual(self.client.post(url, body, content_type='application/json').status_code, 200)
            self.assertEqual(self.client.post(url, body, content_type='application/json').status_code, 409)
        self.assertEqual(SubscriptionPayment.objects.get().amount, self.plan.price)

    def test_priced_offer_cannot_be_claimed_free(self):
        offer = Offer.objects.create(title='Launch', amount=500, max_claims=5, duration_months=12)
        self.client.post(reverse('subscriptions:claim_offer', args=[offer.pk]))
        self.assertFalse(OfferClaim.objects.exists())
        p = self.payment(plan=None, offer=offer, amount=500)
        with self.safaricom_says(0):
            self.callback(p)
        self.assertEqual(OfferClaim.objects.get().user, self.user)

    def test_another_user_cannot_read_my_payment(self):
        p = self.payment()
        self.client.force_login(make_user('nosy'))
        url = reverse('subscriptions:subscription_payment_status', args=[p.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
