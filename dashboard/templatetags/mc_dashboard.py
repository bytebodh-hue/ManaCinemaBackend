from django import template
from django.contrib.admin.views.main import PAGE_VAR

from dashboard import stats
from dashboard.paging import PER_PAGE_CHOICES, PER_PAGE_VAR

register = template.Library()


@register.simple_tag
def mc_home_cards():
    try:
        return stats.home_cards()
    except Exception:  # never break the admin home page over a number
        return []


@register.simple_tag
def mc_page_info(cl):
    """Range shown, prev/next links and per-page links for an admin change list."""
    per = cl.list_per_page
    page = cl.page_num
    total = cl.result_count
    showing_all = cl.show_all and cl.can_show_all
    start = 0 if not total else (1 if showing_all else (page - 1) * per + 1)
    end = total if showing_all else min(total, page * per)
    pages = cl.paginator.num_pages
    return {
        "start": start,
        "end": end,
        "prev_url": cl.get_query_string({PAGE_VAR: page - 1}) if not showing_all and page > 1 else "",
        "next_url": cl.get_query_string({PAGE_VAR: page + 1}) if not showing_all and page < pages else "",
        "per_page_links": [
            (n, cl.get_query_string({PER_PAGE_VAR: n}, [PAGE_VAR]), n == per) for n in PER_PAGE_CHOICES
        ] if total > PER_PAGE_CHOICES[0] else [],
    }


@register.simple_tag(takes_context=True)
def mc_url(context, param, value):
    """Current URL with one query parameter replaced (for the dashboard tables' pagers)."""
    q = context["request"].GET.copy()
    q[param] = value
    return "?" + q.urlencode()
