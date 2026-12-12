from django import template

from app.count_display import count_with_share

register = template.Library()
register.filter("count_with_share", count_with_share)
