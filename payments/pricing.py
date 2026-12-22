"""Portal payment instructions are independent of IMAB's last loan."""
from decimal import Decimal, InvalidOperation

from django.db.models import Q
from django.utils import timezone

from core.models import ProductVersion


def _package(name, price, base, insurance, promo, amounts):
    return dict(name=name, supplier=price, base=base, insurance=insurance, promo=promo, discount=4500,
                instalments={str(m): a for m, a in zip((3, 6, 9, 12, 15, 18, 24), amounts) if a})


DEFAULTS = {
    'silver': _package('BIOGAS SILVER', 49999, 50000, 2, 4001, [16450,8750,6200,4900,4200,3600]),
    'premium': _package('BIOGAS PREMIUM', 54000, 54000, 1, 0, [18014,9757,7005,5417,4634,4112]),
    # The source's 12-month figure is unconfirmed.
    'new49': _package('NEW BIOGAS 49K', 49000, 49000, 1, 0, [15820,8405,6000,None,4000,3500,2875]),
    'new54': _package('NEW BIOGAS 54K', 54000, 54000, 1, 0, [17605,9350,6600,5220,4400,3880]),
}


def validate_packages(packages):
    if not isinstance(packages, dict):
        raise ValueError('Enter a payment package object.')
    for key, item in packages.items():
        if not isinstance(key, str) or len(key) > 64 or not key.isalnum() or not isinstance(item, dict) or set(item) != set(DEFAULTS['silver']):
            raise ValueError('Check the payment package key and fields.')
        if not isinstance(item['name'], str) or not item['name'].strip() or item['name'].strip()[0] in '=+-@':
            raise ValueError('Enter a product name.')
        for field in ('supplier', 'base', 'insurance', 'promo', 'discount'):
            if type(item[field]) is not int or not 0 <= item[field] <= 999999999:
                raise ValueError('Use nonnegative whole amounts and percentage rates.')
        if not item['base'] or item['supplier'] <= item['discount'] or item['insurance'] > 100:
            raise ValueError('Check price, discount and insurance.')
        matrix = item['instalments']
        if not isinstance(matrix, dict) or any(k not in {str(m) for m in range(1,25)}
                or type(v) is not int or v <= 0 for k,v in matrix.items()):
            raise ValueError('Use positive instalments keyed by month count from 1 to 24.')


def packages():
    today = timezone.localdate()
    result = {key: dict(item, version='base-1') for key, item in DEFAULTS.items()}
    versions = ProductVersion.objects.filter(product__active=True, status__in=[ProductVersion.STATUS_PUBLISHED, ProductVersion.STATUS_SCHEDULED], currency='KES', effective_from__lte=today
        ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=today)).exclude(
            payment_packages={}).order_by('effective_from', 'version', 'pk')
    for version in versions:
        for key, item in version.payment_packages.items():
            result[key] = dict(item, version=str(version.pk))
    return result


def money(value):
    try:
        amount = Decimal(str(value))
        if amount.is_finite() and 0 <= amount < 10**10 and amount == amount.quantize(Decimal('.01')):
            return amount
    except InvalidOperation:
        pass
    raise ValueError('Enter a valid KES amount with at most two decimal places.')


def selection(key, previous):
    if key is not None and not isinstance(key, str):
        raise ValueError('Invalid package.')
    if not key:
        return {}
    if key == previous.get('key'):
        return previous
    item = packages().get(key)
    if not item:
        raise ValueError('Select a current payment package.')
    return dict(item, key=key)


def visit_terms(body, months, prior):
    missing = str(body.get('not_on_laf', '')).lower() in ('1','true')
    amount = body.get('monthly_instalment')
    if not missing and amount in ('', None):
        raise ValueError('Enter the monthly instalment or select Not on LAF.')
    amount = None if missing else money(amount)
    if amount == 0:
        raise ValueError('Enter a positive monthly instalment or select Not on LAF.')
    return {'instalment': str(amount) if amount else None, 'not_on_laf': missing, 'months': months,
            'package': selection(body.get('payment_package'), prior.get('package', {}))}


def calculate(farmer, mode, deposit, lgf):
    if deposit is not None:
        deposit = Decimal(str(deposit))
    facts = farmer.payment_terms or {}
    terms = facts.get('package', {})
    warnings = []
    if facts.get('months') and str(facts['months']) != str(farmer.repayment_tenor_months or farmer.repayment_tenor):
        terms = {}
        warnings.append('Tenor changed. Confirm the package again.')
    discount = farmer.discount
    expected = loan = variance = None
    if facts.get('rodi'):
        deposit = money(facts['customer_deposit']) if 'customer_deposit' in facts else None
    if deposit is None:
        warnings.append('HBG deposit missing')
    elif deposit == 0 and lgf and lgf > 0:
        warnings.append('Deposit paid to JBL' if facts.get('paid_jbl') else 'Possible deposit paid to JBL')
    if not terms:
        warnings.append('Confirm payment product')
    elif bool(facts.get('rodi')) != terms.get('key','').startswith('rodi') or (facts.get('rodi') and deposit is None):
        warnings.append('Confirm RODI pricing and customer deposit')
    else:
        price = Decimal(terms['supplier'])
        discount = Decimal(facts.get('discount', terms['discount']))
        if 'discount' in facts and discount != terms['discount']:
            warnings.append('Discount exception')
        if farmer.discount is None:
            warnings.append('Invoice discount missing')
        elif abs(farmer.discount) not in (discount, discount + terms['promo']):
            warnings.append('Check invoice discount')
        if deposit is not None:
            expected = price - discount - deposit
            if expected < 0:
                warnings.append('Check deposit and discount')
                expected = None
            elif farmer.balance_due is not None:
                variance = farmer.balance_due - expected
                if variance:
                    warnings.append('Invoice variance')
        if mode in ('CASH', 'LOAN-JAWABU'):
            loan = Decimal(terms['base'])
            if mode == 'LOAN-JAWABU':
                loan += loan * terms['insurance'] / 100
        else:
            warnings.append('Select a payment mode')
    return dict(product=terms.get('name') or (farmer.payment_product or '').upper(),
                expected_invoice_amount=expected, loan_amount=loan, discount=discount,
                deposit_paid_hbg=deposit, variance=variance, pricing_warnings=warnings)


def review_terms(farmer, payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('package', ''), str):
        raise ValueError('Invalid payment terms.')
    previous = farmer.payment_terms
    package = selection(payload.get('package'), previous.get('package', {}))
    terms = {**previous, 'package': package, 'months': farmer.repayment_tenor_months or farmer.repayment_tenor,
             'paid_jbl': payload.get('paid_jbl') is True, 'rodi': payload.get('rodi') is True}
    terms.pop('customer_deposit', None)
    if terms['rodi'] and payload.get('customer_deposit') not in ('', None):
        terms['customer_deposit'] = str(money(payload['customer_deposit']))
    terms.pop('discount', None)
    if payload.get('discount') not in (None, ''):
        terms['discount'] = str(money(payload['discount']))
    return terms


def reconciliation(rows):
    compared = [Decimal(str(r['hb_invoice_amount'])) - Decimal(str(r['expected_invoice_amount'])) for r in rows
                if all(r.get(k) not in (None, '') for k in ('hb_invoice_amount', 'expected_invoice_amount'))]
    return {'variance': str(sum(compared)) if compared else None, 'compared': len(compared),
            'attention': sum(bool(r.get('pricing_warnings')) for r in rows),
            'incomplete': [k for k in ('expected_invoice_amount','loan_amount')
                           if any(r.get(k) in (None, '') for r in rows)]}
