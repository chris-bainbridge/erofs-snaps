# Sources

Source changes are stored as `git format-patch` series, one directory per
branch, under `sources/<project>/patches/<branch>/`.  Each series applies to
the branch's base commit listed below.  Binary bundles are deliberately not
included; the public upstream repositories plus these text patches are the
complete source record.

Apply a series with:

    git clone <upstream-url> <project>
    git -C <project> checkout <base-commit>
    git -C <project> am sources/<project>/patches/<branch>/*.patch

The patches are modifications of the upstream projects and remain under each
project's own licence, stated below.

## snapd

Upstream: `https://github.com/canonical/snapd.git`
Secondary base: `https://github.com/canonical/ubuntu-core-desktop-snapd.git`
Licence: GPL-3.0 (upstream `COPYING`).

Public fork: `https://github.com/chris-bainbridge/snapd.git`.
None of the branches below is currently published on that fork (checked with
a read-only `git ls-remote`; no `erofs-*` branch exists there).

| branch | base | head | commits | purpose |
|---|---|---|---|---|
| `erofs-desktop26` | `f28d67970c715f6ff63223011304ceb3d3dc0340` (`ucdsnapd/desktop/26`) | `bae80d1985db06ea7fa0130ad710a6a3b0dde7bd` | 25 | deliverable: UC Desktop `desktop/26` fork plus all EROFS support and erofs-utils bundled in the snapd snap.  Used for the C.2-C.5 snapd snap binaries and the ubuntu-image build. |
| `erofs-min-store` | `55d47edf7c9069abe696bfdd6a31edd8c2e127cd` (store snapd base, `2.76.3-70`, on `ucdsnapd/desktop/26`) | `ca98f675123a71a86c090ef34535a4f1bebb7fe6` | 25 | minimal EROFS series on the exact store snapd commit; used by the C.3min V0r build. |
| `erofs-min-2.76` | `58163ecc3eae8d0581d893934115eb354d85f85e` (tag `2.76.3`, canonical) | `7554b622a464de0d38aed7ccf852cd517226f744` | 27 | historical minimal series on `2.76.3`; superseded by `erofs-min-store` because it lacked 70 desktop commits. |
| `erofs-poc` | `86e10055d2a46cb8c1320f9bb1d3fe992b0f2342` (`origin/master`, `2.78-323`) | `0d7222bbcd309214ceecdb30723364f93dcf4d66` | 27 | proof of concept on canonical master; step 4/5 binaries and the EROFS-capable initramfs `snap-bootstrap` (built at `0d7222bbcd`).  `1f33bb1010` is the commit the ubuntu-image binary was built against. |
| `backup/erofs-poc-homedirs-guard` | `1f33bb10105789a8716092391dd589e7e26f1c73` (parent) | `5fca2c858caf49d468d07d38987963e2554a88e1` | 1 | isolated `configstate: allow configuring homedirs on Ubuntu Core (PoC)` commit; backup of the change the image needs for `gdm-homedirs`. |

The backup branch series is one patch against its direct parent `1f33bb1010`,
not the 26-commit range from `origin/master`.  Base commits needed to apply
the series: `f28d67970c`, `55d47edf`, `58163ecc`, `86e1005`.  `55d47edf` is
reachable from `ucdsnapd/desktop/26`.

## ubuntu-image

Upstream: `https://github.com/canonical/ubuntu-image.git`
Licence: GPL-3.0 (upstream `LICENSE`).

Public fork: `https://github.com/chris-bainbridge/ubuntu-image.git`.
The branch below **is** published there at the same head
(`766ae1c2877314c2bcf3a68ca93f24836c6fe3b0`).

| branch | base | head | commits | purpose |
|---|---|---|---|---|
| `fix/propagate-helper-stderr` | `e33f9f4ce4c20ab91c0e982cfe1a3081c29083df` (`origin/main`, tag `3.10.11`) | `766ae1c2877314c2bcf3a68ca93f24836c6fe3b0` | 3 | propagate helper stderr in error messages; this is the binary C.2-C.5 built. |

**EROFS seed support does not come from this repository.**  The three
commits only improve error propagation.  The build copy is a `git archive`
of `766ae1c` plus a `go.mod` replace of `github.com/snapcore/snapd` with the
local snapd tree, and `go.sum` additions made by `go build`.  EROFS support
is in the snapd module (`snapfile.Open`, `snap/erofs`, `cmd/snap-bootstrap`,
`systemd`, ...) checked out at `erofs-poc` `1f33bb1010` when the binary was
built (see `c2/build-ubuntu-image.sh` and `c2/bin/ubuntu-image.provenance`).
The only hand edit is the `replace` directive, archived as
`patches/0003-ubuntu-image-build-gomod.diff`.

## erofs-utils

Upstream: `https://github.com/erofs/erofs-utils.git`
Licence: dual GPL-2.0+ OR MIT for most files in `lib/` and `include/`; MIT
for all other files unless stated otherwise (upstream `COPYING` and
`LICENSES/`).

Public fork: `https://github.com/chris-bainbridge/erofs-utils.git`.
Read-only upstream; only the used commits are included as patches.

| ref | base | head | commits | purpose | public? |
|---|---|---|---|---|---|
| `fix-dedupe-secondary-alg` | `bf89f139e6de6331fd903b71b0f2e06905817458` (`origin/dev`) | `90824c91dbb75046e91670b6abbac96de1e60a0a` | 1 | the commit the host `mkfs.erofs`/`fsck.erofs`/`dump.erofs` were built from (tarball sha256 `d1077d10d20395c4bfd4ca39605e6e8d6847ba3effdbb1c0fa10ce9520295ec5`). | no |
| `fix-interlaced-ztailpacking` | `bf89f139e6de6331fd903b71b0f2e06905817458` | `1f74ce08250048b454d36e735023ee543ba1458b` | 2 | fix for the `-Efragments,ztailpacking` tail corruption, based on `bf89f13`.  Reported upstream as `erofs/erofs-utils#64`. | yes, at `1f74ce0` |
| `fix-interlaced-ztailpacking-90824c9` | `90824c91dbb75046e91670b6abbac96de1e60a0a` | `7d7fc5b555ddd0bca33a917bef9866c361f88491` | 1 | the same mkfs fix rebased on `90824c9`. | no |

The `90824c9` base is the shared local `origin/dev` branch, not upstream
`master`.

## Harness

The harness itself is this repository.  The upstream harness history is not
included; this is a curated, freshly initialised tree containing the scripts,
results and source patches needed to reproduce and re-test the work.
