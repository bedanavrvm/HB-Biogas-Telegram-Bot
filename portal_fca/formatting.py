"""The user-selected FCA date convention; storage remains ISO."""
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def display_date(day):
    return f'{day.day:02}-{MONTHS[day.month - 1]}-{day.year:04}'
