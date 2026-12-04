# IoT-xz build record (C.7 IoT check)

built:      2026-12-03T15:03:27Z
arm:        IoT-xz (shipped compression/block per blob)
model:      dangerous core26, private brand
            ef795ee2008a87c2dcb5fa164f089f5f34cfe4f695dc40425704e122540e18a5  model.model
system-user: 58a59f4f2ca3eb4b525239c95bf3164be7d4142f7ae590ba56e25a146f2fb666  (test user, key-only SSH)
master:     $EROFS_SNAPS_WORK/c7/IoT-xz/IoT-xz-master.img
sha256:     e6d21a4bc21fd970a684569992afb7fe0b2f02b0ff70515c6491dfd0772023b4
size:       4311744512 B
allocated:  1037392 blocks x 512 B = 531144704 B on NVMe
ubuntu-image: 3.10.10
mksquashfs: mksquashfs version 4.7.5 (2026/03/01)
sqfs2tar:   squashfs-tools-ng 1.3.2 (debs provisioned in the RAM scratch)

## blobs (source -> repacked)
name  src_bytes  out_bytes  src_sha256  out_sha256  params
console-conf_88	16769024	15044608	4aab7c8d04e5f25b56eb5e85e97863ac81066fc8813e11a30ce185fcebcb5ba5	a0ff3b490ab0fe141517311f0955be341798cef63492d08f5b5743e9020680a0	- $EROFS_SNAPS_RAM/c7/work-IoT-xz/inputs/console-conf_88.snap -tar -noappend -no-progress -comp xz -b 131072 
core26_380	68288512	64491520	9b7f510c227327a3670028bdc442954deacf75011b6f471593cd9aaf71a04326	a2590ad11754ba544d6488887931b787339258ef290f83d2ff752c19eb7dcf13	- $EROFS_SNAPS_RAM/c7/work-IoT-xz/inputs/core26_380.snap -tar -noappend -no-progress -comp xz -b 131072 
pc_227	1855488	1851392	bc07d323f203a3329e9a55efe23612596ddc14e2b085951b7a912344533e74d2	50e5ba9bc737eda5d902ad9693af2cb645c8bd7f879b1e6cff12892241844f34	- $EROFS_SNAPS_RAM/c7/work-IoT-xz/inputs/pc_227.snap -tar -noappend -no-progress -comp xz -b 131072 
pc-kernel_3419	386187264	385953792	9de3fad178a3e84ec107ee20c90644b195c1f22c6ce7137c84abe4039bd92a68	d543a726859d0587ba2b2cbf76ee674c6341eb254a2b4e30f672bd08cd36d1b9	- $EROFS_SNAPS_RAM/c7/work-IoT-xz/inputs/pc-kernel_3419.snap -tar -noappend -no-progress -comp xz -b 131072 
snapd_26865	51654656	50778112	295983a7a33040db63fe442d57b62c8fb84794f60820b09b2e81f28c181ca100	e740490ad57e7dd4540b9c831b8411ef4ec8161f28b97cba0c234e4519d043a8	- $EROFS_SNAPS_RAM/c7/work-IoT-xz/inputs/snapd_26865.snap -tar -noappend -no-progress -comp xz -b 131072 

## repack wall time per blob (s)
1.51 console-conf_88.snap -comp xz -b 131072
4.06 core26_380.snap -comp xz -b 131072
0.10 pc_227.snap -comp xz -b 131072
5.35 pc-kernel_3419.snap -comp xz -b 131072
1.93 snapd_26865.snap -comp xz -b 131072

## manifest equality
ok console-conf_88.snap
ok core26_380.snap
ok pc_227.snap
ok pc-kernel_3419.snap
ok snapd_26865.snap
