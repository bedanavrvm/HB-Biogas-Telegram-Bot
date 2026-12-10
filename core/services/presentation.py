"""Staff-facing formatting only; never identity matching or financial arithmetic."""
from decimal import Decimal, InvalidOperation


def display_name(value):
    return ' '.join(str(value or '').split()).upper()


def display_money(value, *, grouping=True, blank=''):
    if value is None or value == '':
        return blank
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value).replace(',', ''))
    except (InvalidOperation, ValueError, TypeError):
        return str(value)
    if not amount.is_finite():
        return blank
    if not amount:
        return '0'
    text = format(amount, ',f' if grouping else 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def money_number_format(value):
    amount = Decimal(str(value))
    return '#,##0' if amount == amount.to_integral_value() else '#,##0.' + '#' * max(2, -amount.as_tuple().exponent)


def is_name_field(key):
    return key == 'name' or key.endswith(('_name', '_surname'))
