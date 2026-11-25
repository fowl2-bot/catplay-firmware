# ISSUE277 — approved AirPlay/native dashboard convergence pin

Exact published and independently approved ISSUE276 merge
124fbbfd3d4beb27196ee62491b646130953c873; verified dawnha remote
work/catplay-native-dashboard and exact parents fc2072b95eba11bcbfe7f43b54582c15a3522b19
and 2d5185393a31ab18f34037b238530dfdc916535b. Owner reports 222 combined
C2A tests passed and one ignored; no later AirPlay changes. Two immutable
archive builds verified 951 and 38 committed blob entries and compared
byte-identical. Third explicit stage-reviewed-source invocation validated
both hashes against new pin and reproduced identical archives:
catplay.tar.gz 3187675 B SHA256 b84a0f78299ecce5b4a2487b33e054538d8a5ad44c4d21894a0b161fd47b5b74;
catplay-g-iphone.tar.gz 66224 B SHA256 3558a0c5dac349dd907013644220d363adefcd3afb1df4c87c373cac70bb097a.
Private files retained in build/issue277-private/{bundles,repeated-bundles,staged}.
Dashboard 3d57643 and asset manifest 9bfb0958 unchanged, dashboard asset
regression passed. Existing ignored recipe tarballs and ongoing radio graph
left unchanged. Explicit stage required for later target build.
No new engine compilation, production image, target activation or device work.
ISSUE256 reviewed grant transfer verified and heavy-build claim succeeded;
released slot pending kernel-owner reuse handoff to avoid duplicate LLVM build.
