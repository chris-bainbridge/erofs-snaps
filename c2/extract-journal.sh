#!/bin/bash
# extract-journal.sh <overlay.qcow2> <outdir>
#
# Offline journal extraction from a boot harness overlay, without root:
# convert the overlay to raw, find the ubuntu-data GPT partition, dd it out,
# and copy the system journal tree with debugfs.  Used to read AppArmor
# denials (audit records) that the probe does not collect and that the serial
# console does not carry (they are below the err console level).
#
# Leaves <outdir>/journal/<machine-id>/ ready for `journalctl -D`.
set -euo pipefail
[[ $# -eq 2 ]] || { echo "usage: extract-journal.sh <overlay.qcow2> <outdir>" >&2; exit 2; }
ov=$1 out=$2
[[ -f ${ov} ]] || { echo "no overlay ${ov}" >&2; exit 2; }
mkdir -p "${out}"
work=${out}/work
mkdir -p "${work}"

if [[ ! -f ${work}/data.img ]]; then
	if [[ ! -f ${work}/disk.raw ]]; then
		echo "converting ${ov} -> raw (21.5 GiB)"
		qemu-img convert -p -O raw "${ov}" "${work}/disk.raw"
	fi
	# GPT: ubuntu-data is the 13 GiB partition with the ext4 "ubuntu-data" label
	read -r start size < <(sfdisk -d "${work}/disk.raw" |
		awk '/ubuntu-data"/ {gsub(/[=,]/," "); print $4, $6}')
	[[ -n ${start:-} && -n ${size:-} ]] || { echo "no ubuntu-data partition" >&2; exit 1; }
	echo "ubuntu-data: start=${start} sectors, size=${size} sectors"
	dd if="${work}/disk.raw" of="${work}/data.img" bs=512 skip="${start}" \
		count="${size}" status=none
	rm -f "${work}/disk.raw"
fi

jroot=/system-data/var/log/journal
mid=$(debugfs -R "ls -p ${jroot}" "${work}/data.img" 2>/dev/null |
	tr '/' '\n' | grep -E '^[0-9a-f]{32}$' | head -1)
[[ -n ${mid} ]] || { echo "no journal directory under ${jroot}" >&2; exit 1; }
rm -rf "${out}/journal"
mkdir -p "${out}/journal"
debugfs -R "rdump ${jroot}/${mid} ${out}/journal" "${work}/data.img" >/dev/null 2>&1
echo "journal: ${out}/journal/${mid}"
journalctl -D "${out}/journal/${mid}" --no-pager -b 2>/dev/null |
	grep -c 'apparmor="DENIED"' || true
