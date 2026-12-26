# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import json

from odoo.tools import SQL

KEPT = "pan_accounting_deferral.kept"
ROW = ("origin_line_id", "kind", "deferred_account_id", "date", "amount", "move_id")


def post_init_hook(env):
    env["res.company"].search([])._pan_set_deferral_accounts()
    _bring_back(env)


def uninstall_hook(env):
    """The entries stay. Which invoice each is of is kept as well: installed again, an
    invoice that goes back to draft would else leave them, and be spread twice."""
    env.flush_all()
    env.cr.execute(
        """SELECT id, pan_deferral_origin_id, pan_deferral_cutoff FROM account_move
            WHERE pan_deferral_origin_id IS NOT NULL OR pan_deferral_cutoff"""
    )
    moves = env.cr.fetchall()
    rows = env["pan.deferral.line"].search_fetch([], ROW)
    rows = [
        [row._fields[name].convert_to_write(row[name], row) for name in ROW]
        for row in rows
    ]
    env["ir.config_parameter"].set_param(
        KEPT, json.dumps({"moves": moves, "rows": rows}, default=str)
    )


def _bring_back(env):
    Parameter = env["ir.config_parameter"]
    kept = json.loads(Parameter.get_param(KEPT) or "{}")
    if not kept:
        return
    Parameter.set_param(KEPT, False)
    moves = {move for move, _origin, _cutoff in kept["moves"]}
    moves |= {origin for _move, origin, _cutoff in kept["moves"]}
    moves = set(env["account.move"].browse(moves - {None}).exists().ids)
    for move, origin, cutoff in kept["moves"]:
        if move in moves:
            env.cr.execute(
                SQL(
                    """UPDATE account_move SET pan_deferral_origin_id = %s,
                              pan_deferral_cutoff = %s WHERE id = %s""",
                    origin if origin in moves else None,
                    bool(cutoff),
                    move,
                )
            )
    rows = [dict(zip(ROW, row, strict=True)) for row in kept["rows"]]
    lines = env["account.move.line"].browse({row["origin_line_id"] for row in rows})
    lines = set(lines.exists().filtered(lambda i: i.parent_state == "posted").ids)
    entries = env["account.move"].browse({row["move_id"] for row in rows} - {False})
    entries = set(entries.exists().ids)
    env["pan.deferral.line"].sudo().create(
        [
            {**row, "move_id": row["move_id"] in entries and row["move_id"]}
            for row in rows
            if row["origin_line_id"] in lines
        ]
    )
    env.invalidate_all()
    # Taken back while the module was away
    origins = env["account.move"].browse({move[1] for move in kept["moves"]} - {None})
    origins.exists().filtered(lambda move: move.state != "posted")._pan_undo_deferral()
