"""
Finishes off M-Pesa payments whose callback was late or lost. Run every few
minutes from cron:

    */5 * * * * cd /path/to/app && python manage.py reconcile_mpesa
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from subscriptions.models import SubscriptionPayment
from subscriptions.mpesa import query_stk_status


class Command(BaseCommand):
    help = 'Ask Safaricom about unfinished M-Pesa payments.'

    def handle(self, *args, **options):
        now = timezone.now()
        pending = SubscriptionPayment.objects.filter(status=SubscriptionPayment.STATUS_PENDING)

        for payment in pending.filter(created_at__lt=now - timedelta(seconds=60),
                                      created_at__gte=now - timedelta(days=2))[:20]:
            self.stdout.write(f'payment {payment.pk}: {query_stk_status(payment)}')

        # A prompt lives for about a minute; after two days there is no answer coming.
        for payment in pending.filter(created_at__lt=now - timedelta(days=2)):
            if query_stk_status(payment) == SubscriptionPayment.STATUS_PENDING:
                payment.mark_timeout('No result was received from M-Pesa')
