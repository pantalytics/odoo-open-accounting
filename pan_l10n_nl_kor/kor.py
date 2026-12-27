# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The rules of the kleineondernemersregeling (KOR), each with its source.

Sources (read 2026-12-27):

[KOR]    "Wat betekent meedoen met de kleineondernemersregeling (KOR)?", Belastingdienst,
         https://www.belastingdienst.nl/wps/wcm/connect/bldcontentnl/belastingdienst/zakelijk/btw/hoe_werkt_de_btw/kleineondernemersregeling/wat-betekent-meedoen-met-de-kleineondernemersregeling/
         "U berekent geen btw aan uw klanten." "U vermeldt dan op de factuur dat een
         vrijstelling van toepassing is." "U trekt de btw over uw zakelijke kosten en
         investeringen niet af." "De KOR geldt voor al uw subnummers."
[OMZET]  "Voorwaarden voor deelname aan de KOR",
         https://www.belastingdienst.nl/wps/wcm/connect/nl/btw/content/kor-voorwaarden
[AF]     "Afmelden voor de KOR",
         https://www.belastingdienst.nl/wps/wcm/connect/nl/btw/content/afmelden-kor
[EU]     "Deelnemen aan de EU-KOR en andere btw-regelingen",
         https://www.belastingdienst.nl/wps/wcm/connect/nl/btw/content/deelnemen-aan-de-eu-kor-en-andere-btw-regelingen
[INC]    "Incidenteel btw-aangifte doen",
         https://www.belastingdienst.nl/wps/wcm/connect/bldcontentnl/belastingdienst/zakelijk/btw/btw_aangifte_doen_en_betalen/btw-aangifte-waar-moet-u-aan-denken/incidentele-btw-aangifte
[HERZ]   "Moet ik mijn btw-aftrek herzien vanwege de KOR?", under [KOR]
"""

from datetime import date

# [OMZET] "Per kalenderjaar hebt u een omzet van maximaal € 20.000 ... voor het kalenderjaar
# waarin u zich aanmeldt, én voor het kalenderjaar daarvóór."
LIMIT = 20000
# Our own choice: when to start looking at it
WARN_FROM = 0.8

# The scheme, as a fiscal position. It says which tax becomes which, so another tax can be
# added there, and the Point of Sale can use it.
POSITION = "pan_kor"
SALE = "pan_kor_verkoop"

# [OMZET] counts "leveringen belast met 21%, 9% en 0% btw (uitvoer en intracommunautaire
# leveringen) en leveringen belast met Nederlandse btw die u verlegt naar een andere
# Nederlandse ondernemer". Not "prestaties die belast zijn in een ander land": services
# across the border, installation there, OSS. Of exempt sales only those of real estate,
# payments, finance and insurance count: for those there is a box on the tax.
TURNOVER = (
    SALE,
    "btw_0",
    "btw_9",
    "btw_21",
    "btw_overig",
    "btw_0_d",
    "btw_9_d",
    "btw_21_d",
    "btw_overig_d",
    "btw_verk_0",
    "btw_X0_producten",
    "btw_X1",
)


def back_on(last_day):
    """[AF] No KOR for "de rest van het kalenderjaar waarin u bent afgemeld, en het jaar
    erop"."""
    return date(last_day.year + 2, 1, 1)
