# Kernel / build hand-modifications check

The question was whether the working trees contain edits that are not
reproducible from the committed scripts plus the archived source branches.

## Kernel snap (`c2/work/kernel-snap`, `c2/pc-kernel-erofs-initrd.snap`)

Everything is done by `c2/rebuild-kernel-snap.sh`, which is committed.  The
hand-inserted content is listed in that script and consists of:

- `erofs.ko.zst` copied from the source kernel snap's module tree;
- `usr/lib/modules-load.d/erofs.conf` (`erofs`);
- an `ExecStartPre=/usr/sbin/modprobe erofs` drop-in on
  `snap-initramfs-mounts.service`;
- the patched `snap-bootstrap` built from the snapd `erofs-poc` branch
  (`0d7222bbcd`, sha256 `d3a4caf9...`), plus `dump.erofs`/`fsck.erofs`;
- `usr/lib/snapd/info` version stamp
  `VERSION=2.78+erofs-poc-c2.g0d7222bbcd`.

The initrd is repacked as sorted newc cpio + `zstd -1 -T0`; the UKI signature
is stripped with `sbattach --remove`; `.initrd` is replaced with objcopy and
`SizeOfImage` fixed so grub accepts it.  The work tree's extracted
`initrd/` and `tree/` are derived data, not a source of edits.

The only non-reproducible input is store `pc-kernel` rev 3935
(`2428038a...`, 387,682,304 B).  The derived snap is not included in this
archive; rebuilding a *different* initramfs still needs that source snap.

## snapd binaries (`c2/work/gobin`)

`c2/work/gobin/bin/PROVENANCE` records snapd `erofs-poc` `0d7222bbcd`, Go
1.26.8, and the four binary hashes.  They were built by
`c2/build-snapd-bins.sh` (committed), which uses
`-tags "snapdusergo osusergo"`, PIE, static `snap-update-ns`/`snapctl`,
`-s -w`.  No manual binary edit.

The C.2e/C.3 builds used the `erofs-desktop26` tree instead; their
BUILD-RECORDs list `bae80d1985` and the binary hashes.  The difference is the
branch, not a hand edit.

## ubuntu-image build copy (`c2/ubuntu-image-build`)

`c2/build-ubuntu-image.sh` creates it with `git archive HEAD`, so it cannot
contain uncommitted source edits by construction.  Diffed here against
`git archive 766ae1c`: identical except `go.mod` (the `replace` directive and
one indirect require) and `go.sum` (go build additions).  See
`patches/0003` and `patches/0004`.  EROFS support is in the replaced snapd
module, not in ubuntu-image itself.

## Other scratch trees

- `c2/work/fork-src` is empty.
- `c2/work/erofs-tools/{dump,fsck}.erofs` are copies of the 90824c9 build.
- `c2/gu` is an unpacked guest rootfs; `c2/work/ui-src` is a git clone of
  ubuntu-image; `c2/work/gobin/src` is a snapd source copy.  All derived.
- `c2/sdchk/d` is an extracted snapd snap used to inspect the shipped tree.
- `tools/erofs-dev/src` and `tools/src1.9` are upstream erofs-utils source
  copies; the used commits are in the bundle.

Two stand-alone patch files had no matching local commit by `git patch-id`:
`patches/0001-snapd-homedirs-standalone.patch` and
`patches/0002-snapd-erofs-combined-export.patch`.  They are archived as hand
exports; the branch bundles are authoritative.
