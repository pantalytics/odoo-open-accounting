# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def pre_init_hook(env):
    """Odoo keeps a payment method that was removed from a journal while payments use it,
    without its journal. A new currency on a journal does the same. OCA's
    account_payment_base_oca computes two new fields on every payment method when it is
    installed, then finds one without a journal and stops: "On Manual Payment, the journal
    is not set". What is there already is not computed, so both are made here, with the
    company the payments are of."""
    cr = env.cr
    cr.execute(
        """
        ALTER TABLE account_payment_method_line ADD COLUMN IF NOT EXISTS company_id integer;
        UPDATE account_payment_method_line l SET company_id = j.company_id
          FROM account_journal j WHERE j.id = l.journal_id AND l.company_id IS NULL;
        UPDATE account_payment_method_line l SET company_id = p.company_id
          FROM (SELECT payment_method_line_id AS id, min(company_id) AS company_id
                  FROM account_payment GROUP BY 1) p
         WHERE p.id = l.id AND l.company_id IS NULL;
        UPDATE account_payment_method_line
           SET company_id = (SELECT min(id) FROM res_company) WHERE company_id IS NULL;
        CREATE TABLE IF NOT EXISTS account_payment_method_line_variable_journal_rel (
            method_line_id integer NOT NULL
                REFERENCES account_payment_method_line ON DELETE CASCADE,
            journal_id integer NOT NULL REFERENCES account_journal ON DELETE CASCADE,
            PRIMARY KEY (method_line_id, journal_id));
        CREATE INDEX IF NOT EXISTS account_payment_method_line_v_journal_id_method_line_id_idx
            ON account_payment_method_line_variable_journal_rel (journal_id, method_line_id)
        """
    )
