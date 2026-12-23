# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def uninstall_hook(env):
    """The menus that ours replaced come back."""
    for name in (
        "l10n_nl_tax_statement.menu_account_vat_statement_nl",
        "l10n_nl_xaf_auditfile_export.menu_auditfiles",
    ):
        if menu := env.ref(name, raise_if_not_found=False):
            menu.active = True
