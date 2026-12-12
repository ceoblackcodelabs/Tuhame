"""
M-Pesa Daraja (STK Push) for subscription payments only.

Credentials are read from .env via decouple at call time - never cached,
never hardcoded, so a missing value fails loudly into the payment's own
failure path (SubscriptionPayment.mark_failed) instead of silently
proceeding with an empty string. Required vars (see DEPLOY.md):

  CONSUMER_KEY, CONSUMER_SECRET, PASSKEY, BUSINESS_SHORT_CODE,
  TILL_NUMBER, MPESA_ENVIRONMENT (sandbox|production), SITE_URL
  (already used elsewhere in the app - re-used here to build the callback
  URL rather than adding a second, easy-to-forget MPESA_CALLBACK_URL var).

Every attempt - request built, response received, result applied - is
logged to the 'mpesa' logger at INFO level (see LOGGING in settings.py,
which writes it to mpesa.log). This is a money-handling flow: nothing
here should ever happen silently. Only the access token itself and raw
credentials are kept out of the logs; everything else (amounts, phone
numbers, checkout IDs, response bodies, result codes) is logged in full
so a disputed transaction can always be traced end to end.
"""
import base64
import logging
from datetime import datetime

import requests
from decouple import config
from requests.auth import HTTPBasicAuth
from django.core.cache import cache
from django.db import transaction
from django.urls import reverse
from django.utils.crypto import constant_time_compare, salted_hmac

logger = logging.getLogger('mpesa')


def _safe_int(value):
    """result_code is an IntegerField, but Safaricom sends two different
    kinds of codes into this same code path: numeric STK ResultCodes (0,
    1032, 2001...) and dotted Apigee gateway error codes ("400.002.02").
    Only the former fits the column - anything else (including None)
    saves as NULL instead of crashing the failure-handling path itself."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _environment():
    return config('MPESA_ENVIRONMENT', default='sandbox').strip().lower()


def _base_url():
    return (
        "https://sandbox.safaricom.co.ke"
        if _environment() == "sandbox"
        else "https://api.safaricom.co.ke"
    )


def get_access_token():
    """OAuth token from Safaricom. Returns the token string, or None on
    any failure -- never raises."""
    try:
        consumer_key = config('CONSUMER_KEY', default='')
        consumer_secret = config('CONSUMER_SECRET', default='')

        if not consumer_key or not consumer_secret:
            logger.error("M-Pesa consumer credentials not configured")
            return None

        url = f"{_base_url()}/oauth/v1/generate?grant_type=client_credentials"
        response = requests.get(url, auth=HTTPBasicAuth(consumer_key, consumer_secret), timeout=30)

        if response.status_code == 200:
            logger.info("M-Pesa access token obtained (env=%s)", _environment())
            return response.json().get('access_token')

        logger.error("Failed to get M-Pesa token: HTTP %s: %s", response.status_code, response.text[:500])
        return None
    except Exception as e:
        logger.error("Error getting M-Pesa access token: %s", str(e))
        return None


def callback_token(payment_id):
    """Secret part of one payment's callback URL. Only Safaricom is told it
    (over TLS, inside the STK request), so nobody else can post a result."""
    return salted_hmac('tuhame.mpesa.callback', str(payment_id), algorithm='sha256').hexdigest()[:40]


def valid_callback_token(payment_id, token):
    return constant_time_compare(callback_token(payment_id), token)


def build_callback_url(payment):
    """Returns (callback_url, error_message). error_message is None on
    success. Centralised so both the push and any future re-validation
    (e.g. an admin 'test my callback URL' button) use the exact same
    logic and can never drift apart."""
    site_url = config('SITE_URL', default='')
    if not site_url:
        return None, "SITE_URL not configured - needed to build the M-Pesa callback URL"

    path = reverse('subscriptions:subscription_callback', args=[payment.pk, callback_token(payment.pk)])
    callback_url = f"{site_url.rstrip('/')}{path}"
    if not callback_url.startswith('https://'):
        # Safaricom rejects this outright with "Invalid CallBackURL" - fail
        # fast locally with a message that actually says why, instead of
        # burning an API round-trip to find out. The usual cause: SITE_URL
        # is missing/wrong in .env on this specific server (or an OS-level
        # environment variable is silently overriding the .env file -
        # decouple checks os.environ FIRST, before the .env file).
        return None, (
            f"SITE_URL must be a public HTTPS URL for M-Pesa callbacks "
            f"(currently resolves to: {callback_url})"
        )
    return callback_url, None


def initiate_subscription_stk_push(payment):
    """STK push for a SubscriptionPayment. Never raises -- the calling
    view always gets a clean True/False, with the reason recorded on
    `payment` itself via mark_failed()."""
    logger.info(
        "STK push initiate: payment=%s user=%s plan=%s amount=%s phone=%s env=%s",
        payment.id, payment.user_id, payment.plan_id, payment.amount, payment.phone_number, _environment(),
    )
    try:
        business_short_code = config('BUSINESS_SHORT_CODE', default='')
        till_number = config('TILL_NUMBER', default='')
        passkey = config('PASSKEY', default='')

        if not passkey or not business_short_code:
            logger.error("payment=%s: M-Pesa credentials not configured", payment.id)
            payment.mark_failed(None, "M-Pesa credentials not configured")
            return False

        callback_url, err = build_callback_url(payment)
        if err:
            logger.error("payment=%s: %s", payment.id, err)
            payment.mark_failed(None, err)
            return False
        logger.info("payment=%s: callback URL resolved for %s", payment.id, config('SITE_URL', default=''))

        access_token = get_access_token()
        if not access_token:
            payment.mark_failed(None, "Failed to get access token")
            return False

        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        password = base64.b64encode(
            f"{business_short_code}{passkey}{timestamp}".encode()
        ).decode()

        url = f"{_base_url()}/mpesa/stkpush/v1/processrequest"
        headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
        payload = {
            "BusinessShortCode": business_short_code,
            "Password": password,
            "Timestamp": timestamp,
            # Till number -> CustomerBuyGoodsOnline. If this project ever
            # moves to a paybill instead, switch to CustomerPayBillOnline
            # and drop PartyB back to business_short_code.
            "TransactionType": "CustomerBuyGoodsOnline",
            "Amount": int(payment.amount),
            "PartyA": payment.phone_number,
            "PartyB": till_number or business_short_code,
            "PhoneNumber": payment.phone_number,
            "CallBackURL": callback_url,
            "AccountReference": f"SUB{payment.id}",
            "TransactionDesc": payment.item_name[:100],
        }

        response = requests.post(url, json=payload, headers=headers, timeout=30)
        logger.info("payment=%s: STK push HTTP %s: %s", payment.id, response.status_code, response.text[:1000])

        if response.status_code == 200:
            data = response.json()
            if data.get('ResponseCode') == '0':
                payment.merchant_request_id = data.get('MerchantRequestID')
                payment.checkout_request_id = data.get('CheckoutRequestID')
                payment.save(update_fields=['merchant_request_id', 'checkout_request_id'])
                logger.info(
                    "payment=%s: STK push accepted, checkout_request_id=%s",
                    payment.id, payment.checkout_request_id,
                )
                return True
            error_desc = data.get('ResponseDescription', 'Unknown error')
            logger.error("payment=%s: STK push rejected (200 but ResponseCode != 0): %s", payment.id, data)
            payment.mark_failed(_safe_int(data.get('ResponseCode')), error_desc)
            return False

        # Non-200 from Safaricom's gateway. This is almost always their
        # Apigee error envelope: {"requestId": "...", "errorCode": "...",
        # "errorMessage": "..."} - NOT a ResponseDescription. Parse it
        # properly instead of chopping the raw text at an arbitrary length,
        # which previously hid the one field (errorMessage) that actually
        # explains what's wrong.
        try:
            err = response.json()
            error_code = err.get('errorCode', str(response.status_code))
            error_message = err.get('errorMessage', response.text[:300])
        except ValueError:
            error_code = response.status_code
            error_message = response.text[:300]
        # error_code from this envelope is often a dotted string like
        # "400.002.02", not a number - result_code is an IntegerField, so
        # keep the code in the text (result_desc) and only pass a number
        # (or nothing) to result_code itself. A crash here would leave the
        # payment stuck instead of cleanly marked failed.
        payment.mark_failed(
            _safe_int(error_code), f"[{error_code}] HTTP {response.status_code}: {error_message}",
        )
        return False

    except Exception as e:
        logger.error("payment=%s: STK push error: %s", payment.id, str(e))
        payment.mark_failed(None, str(e))
        return False


# ---------------------------------------------------------------------------
# Result interpretation.
#
# The rule that stops anyone faking a payment: money is only accepted after
# Safaricom itself confirms it when WE ask (STK query). A callback is just the
# prompt to go and ask (and the only place the receipt number comes from).
# ---------------------------------------------------------------------------

# "Still being processed" - not an outcome.
PENDING_CODES = {4999}


def _metadata(callback_data):
    try:
        items = callback_data['Body']['stkCallback']['CallbackMetadata']['Item']
        return {i.get('Name'): i.get('Value') for i in items}
    except (KeyError, TypeError, AttributeError):
        return {}


def apply_result_code(payment, result_code, result_desc, callback_data=None, source='callback'):
    """Applies a CONFIRMED ResultCode to `payment`, once. Safe to call again:
    the row is locked and a completed payment is never touched, so retries
    can't extend a subscription twice. Returns the resulting status."""
    with transaction.atomic():
        current = type(payment).objects.select_for_update().get(pk=payment.pk)
        success = result_code == 0
        # A confirmed success may still correct an earlier failure/timeout.
        if current.status == current.STATUS_COMPLETED or (
            not success and current.status != current.STATUS_PENDING
        ):
            logger.info("payment=%s: %s result_code=%s ignored, already %s",
                        current.id, source, result_code, current.status)
        elif result_code is None or result_code in PENDING_CODES:
            pass
        else:
            logger.info("payment=%s: applying %s result_code=%s result_desc=%r",
                        current.id, source, result_code, result_desc)
            if success:
                stored = callback_data if _metadata(callback_data) else current.callback_payload
                receipt = _metadata(stored).get('MpesaReceiptNumber')
                current.mark_completed(receipt_number=receipt, callback_data=stored or callback_data)
                logger.info("payment=%s: COMPLETED, receipt=%s", current.id, receipt)
            elif result_code == 1032:
                current.mark_cancelled(result_desc, callback_data)
            elif result_code == 1037:
                current.mark_timeout(result_desc, callback_data)
            elif result_code == 2001:
                current.mark_failed(2001, result_desc or "Wrong M-Pesa PIN entered", callback_data)
            else:
                current.mark_failed(_safe_int(result_code), result_desc or "Payment failed", callback_data)
    payment.refresh_from_db()
    return payment.status


def _ask_safaricom(payment):
    """STK Push Query. Returns (result_code, result_desc, data), or None when
    there is no definite answer yet (or we could not ask)."""
    try:
        business_short_code = config('BUSINESS_SHORT_CODE', default='')
        passkey = config('PASSKEY', default='')
        if not passkey or not business_short_code or not payment.checkout_request_id:
            return None

        access_token = get_access_token()
        if not access_token:
            return None

        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        password = base64.b64encode(
            f"{business_short_code}{passkey}{timestamp}".encode()
        ).decode()

        response = requests.post(
            f"{_base_url()}/mpesa/stkpushquery/v1/query",
            json={
                "BusinessShortCode": business_short_code,
                "Password": password,
                "Timestamp": timestamp,
                "CheckoutRequestID": payment.checkout_request_id,
            },
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            timeout=20,
        )
        logger.info("payment=%s: STK query HTTP %s: %s", payment.id, response.status_code, response.text[:1000])
        if response.status_code != 200:
            return None  # e.g. 500.001.1001 "being processed", or rate limited
        data = response.json()
        result_code = _safe_int(data.get('ResultCode'))
        if result_code is None or result_code in PENDING_CODES:
            return None
        return result_code, data.get('ResultDesc', ''), data
    except Exception as e:
        logger.error("payment=%s: STK query error: %s", payment.id, str(e))
        return None


def handle_callback(payment, callback_data):
    """A result posted to this payment's secret URL."""
    stk = callback_data['Body']['stkCallback']
    result_code = _safe_int(stk.get('ResultCode'))
    result_desc = str(stk.get('ResultDesc', ''))[:500]

    if payment.status == payment.STATUS_COMPLETED:
        # Confirmed by query first: the callback still brings the receipt.
        receipt = _metadata(callback_data).get('MpesaReceiptNumber')
        if receipt and not payment.mpesa_receipt_number:
            payment.mpesa_receipt_number = str(receipt)[:50]
            payment.callback_payload = callback_data
            payment.save(update_fields=['mpesa_receipt_number', 'callback_payload'])
        return payment.status

    if result_code != 0:
        return apply_result_code(payment, result_code, result_desc, callback_data, source='callback')

    meta = _metadata(callback_data)
    amount = meta.get('Amount')
    if not meta.get('MpesaReceiptNumber') or not isinstance(amount, (int, float)) or amount < int(payment.amount):
        logger.error("payment=%s: success callback rejected (amount=%r, expected %s)",
                     payment.id, amount, payment.amount)
        return payment.status

    # Keep it, then confirm. If Safaricom can't answer right now the payment
    # stays pending and the status poll / reconcile_mpesa finishes the job.
    payment.callback_payload = callback_data
    payment.save(update_fields=['callback_payload'])
    verdict = _ask_safaricom(payment)
    if verdict is None:
        return payment.status
    code, desc, data = verdict
    if code != 0:
        logger.error("payment=%s: callback claimed success but Safaricom says %s %r", payment.id, code, desc)
    return apply_result_code(payment, code, desc, callback_data if code == 0 else data, source='verify')


def query_stk_status(payment):
    """Asks Safaricom what happened to a push we haven't completed. Never
    guesses: without a definite answer the payment is left as it is. Returns
    the resulting status, never raises."""
    payment.refresh_from_db()
    if payment.status == payment.STATUS_COMPLETED or not payment.checkout_request_id:
        return payment.status
    # Safaricom throttles this API hard; one question per payment per 5s.
    if not cache.add(f'mpesa-query:{payment.pk}', 1, 5):
        return payment.status
    verdict = _ask_safaricom(payment)
    if verdict is None:
        return payment.status
    code, desc, data = verdict
    return apply_result_code(payment, code, desc, callback_data=data, source='query')
