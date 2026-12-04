"""Accounts: email, verification, password reset and password change (docs/accounts.md).

- :mod:`library.accounts.models`: the ``account_tokens`` table.
- :mod:`library.accounts.tokens`: single-use, expiring tokens, stored as digests.
- :mod:`library.accounts.mail`: the mail transports (SMTP, memory, disabled).
- :mod:`library.accounts.templates`: the plain-text messages.
- :mod:`library.accounts.service`: the flows the routes and the CLI call.
- :mod:`library.accounts.tasks`: the job that mints a token and sends its mail.
- :mod:`library.accounts.limits`: rate limits on the anonymous account routes.
"""
