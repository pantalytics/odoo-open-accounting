# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def migrate(cr, version):
    """The ICP lines had only the company of the return itself. No amount changes."""
    cr.execute(
        """UPDATE pan_l10n_nl_icp_line line
              SET company_id = statement.company_id
             FROM l10n_nl_vat_statement statement
            WHERE statement.id = line.statement_id AND line.company_id IS NULL"""
    )
