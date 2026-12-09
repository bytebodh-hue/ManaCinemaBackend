"""Per-page choice for every admin list (25 / 50 / 100 / 200), remembered per list in the session.

Django's ChangeList treats unknown query parameters as filters, so ?per_page=… is taken
off the request here and the chosen size is passed in as list_per_page."""

import inspect

from django.contrib.admin.views.main import ChangeList

PER_PAGE_VAR = "per_page"
PER_PAGE_CHOICES = (25, 50, 100, 200)
_INIT = inspect.signature(ChangeList.__init__)


class PagedChangeList(ChangeList):
    def __init__(self, request, *args, **kwargs):
        bound = _INIT.bind(self, request, *args, **kwargs)
        model = bound.arguments["model"]
        key = f"mc_per_page:{model._meta.label_lower}"
        chosen = request.GET.get(PER_PAGE_VAR)
        if chosen is not None:
            request.GET = request.GET.copy()
            del request.GET[PER_PAGE_VAR]
            if chosen.isdigit() and int(chosen) in PER_PAGE_CHOICES and hasattr(request, "session"):
                request.session[key] = int(chosen)
        saved = request.session.get(key) if hasattr(request, "session") else None
        if saved in PER_PAGE_CHOICES:
            bound.arguments["list_per_page"] = saved
        args = bound.args[2:]  # drop self, request
        super().__init__(request, *args, **bound.kwargs)


def get_changelist(self, request, **kwargs):
    return PagedChangeList


def page_of(items, request, param, per_page):
    """(page, elided page numbers) for a plain list or queryset shown on a dashboard page."""
    from django.core.paginator import Paginator

    paginator = Paginator(items, per_page)
    page = paginator.get_page(request.GET.get(param))
    return page, list(paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1))
