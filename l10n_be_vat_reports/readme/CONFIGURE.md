The two schemas in `reports/` import two others that are not part of this module.
To have every file checked against the complete schemas, put these in the same
folder, under exactly these names:

- `reports/IntervatInputCommon_v0_9.xsd`
- `reports/IntervatIsoTypes_v0_9.xsd`

They come with the technical documentation of Intervat (FPS Finance). Without
them the file is made, but not checked against the schemas.
