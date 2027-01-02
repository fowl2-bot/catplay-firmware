FILESEXTRAPATHS:prepend:clk-mini-ultra := "${THISDIR}/files:"

SRC_URI:append:clk-mini-ultra = " \
    file://clk-mini-ultra-add-x1600-ax1800m-dtb.patch \
    file://clk-mini-ultra-reduce-appended-dtb-padding.patch \
"

SRC_URI:append:clk-mini-ultra-nor = " \
    file://clk-mini-ultra-nor_defconfig \ 
    file://arch/mips/boot/dts/ingenic/carlinkit-mini-ultra-nor.dts \
"

SRC_URI:append:clk-mini-ultra-nor-recov = " \
    file://clk-mini-ultra-nor_defconfig \ 
    file://arch/mips/boot/dts/ingenic/carlinkit-mini-ultra-nor.dts \
"

COMPATIBLE_MACHINE:append = "|clk-mini-ultra-nor|clk-mini-ultra-recov"

python do_patch:append:clk-mini-ultra() {
    import os
    import shutil

    relpath = os.path.join(
        "arch", "mips", "boot", "dts", "ingenic",
        "carlinkit-mini-ultra-nor.dts",
    )
    src = os.path.join(d.getVar("UNPACKDIR"), relpath)
    dst = os.path.join(d.getVar("S"), relpath)
    shutil.copy2(src, dst)
    os.chmod(dst, 0o644)
}
