# V851SE experimental firmware integration: unlike the reference V851S3
# machine, this board has no hard-coded flash map or shared PCB override.
# Include the actual CatPlay service and USB gadget driver in its immutable
# system image without inheriting another board's NAND/OTA settings.
PACKAGE_INSTALL:append:v851se-yunlian = " catplay catplay-g-iphone "
