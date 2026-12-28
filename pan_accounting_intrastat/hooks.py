# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

UNITS = {
    "intrastat_product.intrastat_unit_m2": "uom.product_uom_square_meter",
    "intrastat_product.intrastat_unit_m3": "uom.product_uom_cubic_meter",
}


def post_init_hook(env):
    """The OCA leaves these two without the unit of measure Odoo has for them"""
    for unit, uom in UNITS.items():
        unit = env.ref(unit, raise_if_not_found=False)
        uom = env.ref(uom, raise_if_not_found=False)
        if unit and uom and not unit.uom_id:
            unit.uom_id = uom
