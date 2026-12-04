# Hand-written / uncommitted patches

These are diffs found in the scratch tree that did not correspond to any
commit in the local source repositories (checked by `git patch-id`).  They
are archived as-is; none has been applied by this archive step.

| file | what it is |
|---|---|
| `0001-snapd-homedirs-standalone.patch` | `Support confined GDM greeter on Core`: apparmor/configstate/sandbox changes for homedirs on Ubuntu Core.  No local commit has this patch-id; the branch instead carries the imported homedirs commit `404b27d164` / `50e18433cc`. |
| `0002-snapd-erofs-combined-export.patch` | a 60-file combined diff export of the EROFS snapd work (build-aux snapcraft erofs-utils bundling, snap-bootstrap, systemd mount options, snap-update-ns, tests, ...).  It matches no single local commit or branch-vs-base diff by patch-id; kept as the hand export.  Use the bundle/patch series in `sources/snapd/` as the authoritative source. |
| `0003-ubuntu-image-build-gomod.diff` | the only edit in `$EROFS_SNAPS_WORK/c2/ubuntu-image-build`: `replace github.com/snapcore/snapd => $EROFS_SNAPD_REPO` plus one indirect require. |
| `0004-ubuntu-image-build-gosum.diff` | the `go.sum` additions made by `go build` in that copy. |

The ubuntu-image source itself has no uncommitted edits: `diff -r` against
`git archive 766ae1c` is clean apart from `go.mod`/`go.sum`.  The EROFS seed
support comes from the snapd module, not from ubuntu-image commits.
