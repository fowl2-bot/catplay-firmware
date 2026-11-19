# zlib.net moves older releases into fossils/ when a new version is released.
# The upstream 1.3.2 URL now returns 404; the OE premirror fallback can be
# defeated by a stale cached error page. Keep the upstream SHA256 unchanged.
SRC_URI:remove = "https://zlib.net/${BP}.tar.gz"
SRC_URI:append = " https://zlib.net/fossils/${BP}.tar.gz"
