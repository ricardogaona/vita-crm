from django import template

from ui.lists import default_list_url

register = template.Library()


@register.simple_tag
def list_url(viewname):
    return default_list_url(viewname)
