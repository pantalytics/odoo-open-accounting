Stand-ins for the two schemas that `reports/*.xsd` import and that this module
does not have: `IntervatInputCommon_v0_9.xsd` and `IntervatIsoTypes_v0_9.xsd`.

Written by hand for the tests, from what the two schemas in `reports/` say about
the types they use. They are not the schemas of the FPS Finance: a file that
passes here can still be refused there. Nothing outside the tests reads them,
and the tests stop using them as soon as the real files are in `reports/`.
