# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

SECRETS = (
    "username",
    "password",
    "passphrase",
    "key",
    "certificate",
    "certificate_private_key",
    "gocardless_token",
    "gocardless_refresh_token",
)


def uninstall_hook(env):
    """The OCA modules stay, and let every bookkeeper read what this one hides."""
    providers = env["online.bank.statement.provider"].with_context(active_test=False)
    providers.search([]).write({**dict.fromkeys(SECRETS, False), "active": False})
