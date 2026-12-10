from django import template

from core.services.presentation import display_money, display_name

register = template.Library()
register.filter('display_money', display_money)
register.filter('display_name', display_name)
