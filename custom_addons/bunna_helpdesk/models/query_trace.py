"""Temporary diagnostic: log which code lines send the most SQL queries."""
import collections
import contextlib
import logging
import sys

_logger = logging.getLogger(__name__)


@contextlib.contextmanager
def trace_queries(cr, label, top=15):
    sites = collections.Counter()
    original = cr.execute

    def execute(*args, **kwargs):
        frame, path = sys._getframe(1), []
        while frame and len(path) < 3:
            name = frame.f_code.co_filename.replace("\\", "/")
            if "custom_addons" in name or "bunna_helpdesk" in name:
                if not name.endswith("query_trace.py"):
                    path.append("%s:%d %s" % (name.rsplit("/", 1)[-1], frame.f_lineno, frame.f_code.co_name))
            frame = frame.f_back
        sites[" <- ".join(path) or "outside custom modules"] += 1
        return original(*args, **kwargs)

    cr.execute = execute
    try:
        yield
    finally:
        del cr.execute
        for site, count in sites.most_common(top):
            _logger.info("%s: %d queries from %s", label, count, site)
