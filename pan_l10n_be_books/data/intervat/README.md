# Intervat's schemas go here

The XML file of the VAT return is **not checked against Intervat's current schema**: the
site refuses scripts, so nobody has put the schemas here yet.

1. In a browser, download the XSD files of the periodic VAT return from the technical
   documentation of Intervat (FPS Finance): `NewTVA-in_*.xsd` and the
   `IntervatInputCommon_*.xsd` that it imports.
2. Put them in this folder with their own names. Nothing is loaded from anywhere else.
3. On a closed return, press Check Again. New files are checked when a return is closed.

Look at the terms of the FPS Finance before you commit the files.
