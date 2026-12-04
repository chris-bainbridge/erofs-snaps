# IoT-zstd build record (C.7 IoT check)

built:      2026-12-03T15:04:07Z
arm:        IoT-zstd (squashfs zstd 128K, except pc-kernel)
model:      dangerous core26, private brand
            ef795ee2008a87c2dcb5fa164f089f5f34cfe4f695dc40425704e122540e18a5  model.model
system-user: 58a59f4f2ca3eb4b525239c95bf3164be7d4142f7ae590ba56e25a146f2fb666  (test user, key-only SSH)
master:     $EROFS_SNAPS_WORK/c7/IoT-zstd/IoT-zstd-master.img
sha256:     0c9384159f76ee4638979398741b94c0c0eea943605e9ee828df165e8eac2a85
size:       4311744512 B
allocated:  1828352 blocks x 512 B = 936116224 B on NVMe
            (the clean copy was 544129024 B; the in-place kernel repair
             allocated a second 386 MB copy and left the old clusters in
             the sparse file - recorded, not a second copy-out)
ubuntu-image: 3.10.10
mksquashfs: mksquashfs version 4.7.5 (2026/03/01)
sqfs2tar:   squashfs-tools-ng 1.3.2 (debs provisioned in the RAM scratch)

## blobs (source -> repacked)
name  src_bytes  out_bytes  src_sha256  out_sha256  params
console-conf_88	16769024	15933440	4aab7c8d04e5f25b56eb5e85e97863ac81066fc8813e11a30ce185fcebcb5ba5	7c69595e56272603a03044a25faed4d59f3b372f93ecc34cee8681c8ca7cee05	- $EROFS_SNAPS_RAM/c7/work-IoT-zstd/inputs/console-conf_88.snap -tar -noappend -no-progress -comp zstd -b 131072 
core26_380	68288512	70791168	9b7f510c227327a3670028bdc442954deacf75011b6f471593cd9aaf71a04326	522df7517188fc36ffb9483d957acd75f9f488c3853e81d728277b09f2347f8c	- $EROFS_SNAPS_RAM/c7/work-IoT-zstd/inputs/core26_380.snap -tar -noappend -no-progress -comp zstd -b 131072 
pc_227	1855488	1937408	bc07d323f203a3329e9a55efe23612596ddc14e2b085951b7a912344533e74d2	2bdf79f372ff32dbcfdc986e6f07fb360538a8abf16863949e1d38546ddaf273	- $EROFS_SNAPS_RAM/c7/work-IoT-zstd/inputs/pc_227.snap -tar -noappend -no-progress -comp zstd -b 131072 
pc-kernel_3419	386187264	385953792	9de3fad178a3e84ec107ee20c90644b195c1f22c6ce7137c84abe4039bd92a68	d543a726859d0587ba2b2cbf76ee674c6341eb254a2b4e30f672bd08cd36d1b9	kept xz repack (same bytes as IoT-xz; signed grub cannot read zstd)
snapd_26865	51654656	55672832	295983a7a33040db63fe442d57b62c8fb84794f60820b09b2e81f28c181ca100	bd57d9f362e4f78cc5ae10c4c8881c39d74254a97cba178262c2a6b47cb484a1	- $EROFS_SNAPS_RAM/c7/work-IoT-zstd/inputs/snapd_26865.snap -tar -noappend -no-progress -comp zstd -b 131072 

## repack wall time per blob (s)
1.44 console-conf_88.snap -comp zstd -b 131072
3.67 core26_380.snap -comp zstd -b 131072
0.07 pc_227.snap -comp zstd -b 131072
kept pc-kernel_3419.snap (xz repack, bootloader constraint)
1.73 snapd_26865.snap -comp zstd -b 131072

## manifest equality
ok console-conf_88.snap
ok core26_380.snap
ok pc_227.snap
ok pc-kernel_3419.snap
ok snapd_26865.snap

## pc-kernel exception (recorded 2026-12-03, before any data boot)

The first IoT-zstd build repacked every blob, including pc-kernel, with zstd.
That image does not boot: the signed grub in install mode loop-mounts the
kernel snap with its own squashfs driver, which has no zstd support, and
reports "error: unknown filesystem" and "Failed to boot both default and
fallback entries".  The zstd pc-kernel blob in the master was therefore
replaced in place (mtools) with the xz/128K repack that IoT-xz uses, so
pc-kernel is byte-identical in both arms (sha256 d543a726...) and only the
other four blobs differ by container compression.  This is the C.5 V1/V0L
bootloader constraint, not a format result.  Master sha256 after the repair:
0c9384159f76ee4638979398741b94c0c0eea943605e9ee828df165e8eac2a85.  The xz arm was booted before and after the
decision; this arm was only ever booted after the repair.
