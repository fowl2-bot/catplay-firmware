```
=> printenv
aw-ubi-spinand.ubootblks=24
boot_fastboot=fastboot
boot_from_partion=rootfs
boot_normal=sunxi_flash read 44800000 ${boot_partition};bootm 44800000
boot_partition=boot
boot_recovery=ubi read 44800000 boot2;bootm 44800000
bootargs=mtdparts=nand:1024k@0(boot0)ro,3072k@1048576(uboot)ro,1024k@4194304(secure_storage)ro,-(sys) ubi.mtd=sys ubi.block=0,rootfs earlyprintk=sunxi-uart,0x02500000 clk_ignore_unused initcall_debug=0 console=ttyS0,115200 loglevel=7 root=/dev/ubiblock
0_7 rootfstype=squashfs init=pseudo_init partitions=mbr@ubi0_0:boot-res@ubi0_1:env@ubi0_2:env-redund@ubi0_3:boot@ubi0_4:rootfs@ubi0_5:rootfs_data@ubi0_6:recovery@ubi0_7:UDISK@ubi0_8: cma= snum= mac_addr= wifi_mac= bt_mac= specialstr= gpt=1
bootcmd=run setargs_nand_ubi boot_normal
bootdelay=1
coherent_pool=32K
console=ttyS0,115200
earlyprintk=sunxi-uart,0x02500000
fastboot_key_value_max=0x8
fastboot_key_value_min=0x2
fdtaddr=42000000
fdtcontroladdr=41eaee70
filesize=10000
force_normal_boot=1
init=pseudo_init
initcall_debug=0
loglevel=7
mmc_root=/dev/mmcblk0p4
mtd_name=sys
mtdids=nand0=nand
mtdparts=mtdparts=nand:1024k@0(boot0)ro,3072k@1048576(uboot)ro,1024k@4194304(secure_storage)ro,-(sys)
nand_root=/dev/ubiblock0_5
nor_root=/dev/mtdblock3
partition=nand0,0
partitions=mbr@ubi0_0:boot-res@ubi0_1:env@ubi0_2:env-redund@ubi0_3:boot@ubi0_4:rootfs@ubi0_5:rootfs_data@ubi0_6:recovery@ubi0_7:UDISK@ubi0_8:
rdinit=/rdinit
recovery_key_value_max=0x13
recovery_key_value_min=0x10
root_partition=rootfs
rootfstype=squashfs
rotpk_status=0
setargs_mmc=setenv  bootargs earlyprintk=${earlyprintk} clk_ignore_unused initcall_debug=${initcall_debug} console=${console} loglevel=${loglevel} root=${mmc_root}  rootwait init=${init} partitions=${partitions} cma=${cma} mac_addr=${mac} wifi_mac=${wi
fi_mac} bt_mac=${bt_mac} selinux=${selinux} specialstr=${specialstr} coherent_pool=${coherent_pool} ion_carveout_list=${reserve_list}
setargs_nand=setenv bootargs earlyprintk=${earlyprintk} clk_ignore_unused initcall_debug=${initcall_debug} console=${console} loglevel=${loglevel}  ubi.mtd=${mtd_name} root=${nand_root} rootfstype=${rootfstype} rootwait init=${init} rdinit=${rdinit} pa
rtitions=${partitions} cma=${cma} mac_addr=${mac} wifi_mac=${wifi_mac} bt_mac=${bt_mac} selinux=${selinux} specialstr=${specialstr} coherent_pool=${coherent_pool} ion_carveout_list=${reserve_list}
setargs_nand_ubi=setenv bootargs ${mtdparts} ubi.mtd=${mtd_name} ubi.block=0,${root_partition} earlyprintk=${earlyprintk} clk_ignore_unused initcall_debug=${initcall_debug} console=${console} loglevel=${loglevel} root=${nand_root} rootfstype=${rootfsty
pe} init=${init} partitions=${partitions} cma=${cma} snum=${snum} mac_addr=${mac} wifi_mac=${wifi_mac} bt_mac=${bt_mac} specialstr=${specialstr} gpt=1
setargs_nor=setenv bootargs  earlyprintk=${earlyprintk} clk_ignore_unused initcall_debug=${initcall_debug} console=${console} loglevel=${loglevel} root=${nor_root} rootwait init=${init} rdinit=${rdinit} partitions=${partitions} cma=${cma} coherent_pool
=${coherent_pool} ion_carveout_list=${reserve_list}
ubi_attach_mtdnum=3
verify=N

Environment size: 3163/131067 bytes
```
```
=> mtdparts

device nand0 <nand>, # parts = 4
 #: name                size            offset          mask_flags
 0: boot0               0x00100000      0x00000000      1
 1: uboot               0x00300000      0x00100000      1
 2: secure_storage      0x00100000      0x00400000      1
 3: sys                 0x07b00000      0x00500000      0

active partition: nand0,0 - (boot0) 0x00100000 @ 0x00000000
```
```
=> ubi info
UBI: MTD device name:            "sys"
UBI: MTD device size:            123 MiB
UBI: physical eraseblock size:   262144 bytes (256 KiB)
UBI: logical eraseblock size:    258048 bytes
UBI: number of good PEBs:        492
UBI: number of bad PEBs:         0
UBI: smallest flash I/O unit:    4096
UBI: VID header offset:          2048 (aligned 2048)
UBI: data offset:                4096
UBI: max. allowed volumes:       128
UBI: wear-leveling threshold:    4096
UBI: number of internal volumes: 1
UBI: number of user volumes:     9
UBI: available PEBs:             172
UBI: total number of reserved PEBs: 320
UBI: number of PEBs reserved for bad PEB handling: 20
UBI: max/mean erase counter: 93/60
```
```
=> ubi info l
Volume information dump:
        vol_id          0
        reserved_pebs   17
        alignment       1
        data_pad        0
        vol_type        3
        name_len        3
        usable_leb_size 258048
        used_ebs        17
        used_bytes      4386816
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            mbr
Volume information dump:
        vol_id          1
        reserved_pebs   4
        alignment       1
        data_pad        0
        vol_type        3
        name_len        8
        usable_leb_size 258048
        used_ebs        4
        used_bytes      1032192
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            boot-res
Volume information dump:
        vol_id          2
        reserved_pebs   3
        alignment       1
        data_pad        0
        vol_type        3
        name_len        3
        usable_leb_size 258048
        used_ebs        3
        used_bytes      774144
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            env
Volume information dump:
        vol_id          3
        reserved_pebs   3
        alignment       1
        data_pad        0
        vol_type        3
        name_len        10
        usable_leb_size 258048
        used_ebs        3
        used_bytes      774144
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            env-redund
Volume information dump:
        vol_id          4
        reserved_pebs   26
        alignment       1
        data_pad        0
        vol_type        3
        name_len        4
        usable_leb_size 258048
        used_ebs        26
        used_bytes      6709248
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            boot
Volume information dump:
        vol_id          5
        reserved_pebs   66
        alignment       1
        data_pad        0
        vol_type        3
        name_len        6
        usable_leb_size 258048
        used_ebs        66
        used_bytes      17031168
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            rootfs
Volume information dump:
        vol_id          6
        reserved_pebs   26
        alignment       1
        data_pad        0
        vol_type        3
        name_len        5
        usable_leb_size 258048
        used_ebs        26
        used_bytes      6709248
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            boot2
Volume information dump:
        vol_id          7
        reserved_pebs   69
        alignment       1
        data_pad        0
        vol_type        3
        name_len        7
        usable_leb_size 258048
        used_ebs        69
        used_bytes      17805312
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            rootfs2
Volume information dump:
        vol_id          8
        reserved_pebs   82
        alignment       1
        data_pad        0
        vol_type        3
        name_len        5
        usable_leb_size 258048
        used_ebs        82
        used_bytes      21159936
        last_eb_bytes   258048
        corrupted       0
        upd_marker      0
        name            UDISK
Volume information dump:
        vol_id          2147479551
        reserved_pebs   2
        alignment       1
        data_pad        0
        vol_type        3
        name_len        13
        usable_leb_size 258048
        used_ebs        2
        used_bytes      516096
        last_eb_bytes   2
        corrupted       0
        upd_marker      0
        name            layout volume
```
