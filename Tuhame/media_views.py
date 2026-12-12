"""
Serves /media/. Listing photos, avatars and blog images are public; tenant IDs,
contracts, signatures, receipts and reports are private - only the people on
that record (and superusers) get them. Anyone else sees a 404, so a URL can't
even be used to confirm a file exists.
"""
import posixpath

from django.conf import settings
from django.db.models import Q
from django.http import Http404
from django.views.static import serve

PRIVATE_PREFIXES = ('clients/', 'contracts/', 'payments/', 'bills/', 'reports/', 'profiles/qr_codes/')


def _on_record(user, path):
    """Is `user` the landlord or the tenant/client on the record holding `path`?"""
    from clients.models import Bill, Client, ClientDocument
    from contracts.models import Contract, ContractSignature
    from payments.models import Payment
    from Report.models import Report

    if path.startswith('clients/'):
        from clients.views import user_can_access_client
        clients = [d.client for d in ClientDocument.objects.filter(file=path).select_related('client')]
        clients += list(Client.objects.filter(id_document=path))
        return any(c.user_id == user.id or user_can_access_client(user, c) for c in clients)
    if path.startswith('contracts/signatures/'):
        return ContractSignature.objects.filter(signature_file=path).filter(
            Q(contract__property__owner=user) | Q(contract__client__user=user)
        ).exists()
    if path.startswith('contracts/'):
        return Contract.objects.filter(contract_file=path).filter(
            Q(property__owner=user) | Q(client__user=user)
        ).exists()
    if path.startswith('payments/'):
        return Payment.objects.filter(receipt_file=path).filter(
            Q(invoice__property__owner=user) | Q(client__user=user)
        ).exists()
    if path.startswith('bills/'):
        return Bill.objects.filter(receipt=path).filter(Q(property__owner=user) | Q(user=user)).exists()
    if path.startswith('reports/'):
        return Report.objects.filter(Q(pdf_file=path) | Q(excel_file=path), generated_by=user).exists()
    return False


def media(request, path):
    # Normalise BEFORE deciding, so 'profiles/../contracts/x.pdf' can't slip through.
    path = posixpath.normpath(path).lstrip('/')
    private = path.lower().startswith(PRIVATE_PREFIXES)
    if private:
        user = request.user
        if not user.is_authenticated or not (user.is_superuser or _on_record(user, path)):
            raise Http404
    response = serve(request, path, document_root=settings.MEDIA_ROOT)
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store' if private else 'public, max-age=604800'
    return response
