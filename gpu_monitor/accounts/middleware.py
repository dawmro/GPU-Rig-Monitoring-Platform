from django.conf import settings


class SyncUserLanguageMiddleware:
    """Persist the language chosen in the nav selector onto the user row.

    Django's ``set_language`` view (``/i18n/``) only sets the language cookie for a
    year; it knows nothing about the account. Alert mail is rendered by a cron
    command with no request, so it needs the language stored on the user. This
    middleware copies the cookie to ``User.language`` on every authenticated
    request where they differ — which also picks up a cookie an existing user
    already has, so no data migration is needed.

    Requests to ``/i18n/`` are skipped: ``set_language`` sets the new cookie on its
    own response, so this middleware would still see the *previous* cookie and
    write that over the new choice. The next request after the redirect syncs it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if request.user.is_authenticated and not request.path.startswith('/i18n/'):
            cookie_name = settings.LANGUAGE_COOKIE_NAME
            cookie = request.COOKIES.get(cookie_name)
            valid_languages = dict(settings.LANGUAGES)

            if cookie in valid_languages and cookie != request.user.language:
                request.user.language = cookie
                request.user.save(update_fields=['language'])
            elif cookie is None and request.user.language:
                # No cookie in this browser yet (new device, cleared cookies):
                # start the UI in the language saved on the account.
                response.set_cookie(
                    cookie_name,
                    request.user.language,
                    max_age=settings.LANGUAGE_COOKIE_AGE,
                )

        return response