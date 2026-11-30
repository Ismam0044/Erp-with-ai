import time

from django.db import connection


class ServerTimingMiddleware:
    """Adds a Server-Timing header: total server time, plus database time and
    query count. Visible in the browser's DevTools (Network -> Timing), which
    makes it easy to see whether a slow page is the server, the database
    (e.g. a far-away Neon region) or the network."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        stats = {"count": 0, "time": 0.0}

        def track(execute, sql, params, many, context):
            started = time.perf_counter()
            try:
                return execute(sql, params, many, context)
            finally:
                stats["count"] += 1
                stats["time"] += time.perf_counter() - started

        started = time.perf_counter()
        with connection.execute_wrapper(track):
            response = self.get_response(request)
        total_ms = (time.perf_counter() - started) * 1000
        response["Server-Timing"] = (
            f'app;dur={total_ms:.1f};desc="Django", '
            f'db;dur={stats["time"] * 1000:.1f};desc="{stats["count"]} queries"'
        )
        return response
