# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def uninstall_hook(env):
    """What is posted stays. What waits for its day would go on without its loan."""
    waiting = env["account.move"].search(
        [("pan_loan_id", "!=", False), ("state", "=", "draft")]
    )
    waiting.with_context(pan_loan_undo=True)._pan_take_back()
