#!/bin/bash
# bench/prep-guest.sh -- turn a fresh bench VM into the reusable benchmark
# state (bench-prep.qcow2).  Run as root in the guest; see bench/README.md
# for the surrounding host steps.
#
# It is idempotent enough to re-run, but bench-prep.qcow2 must be created
# from a clean boot of the throwaway overlay (never from a live session).
#
# What it does:
#   1. ext4 data disk on /dev/vdb mounted at /mnt/data (+ fstab by label)
#   2. benchmark tools: erofs-utils, squashfs-tools, Xvfb, xdotool, mesa-utils
#   3. firefox and its three content providers at the payload revisions,
#      asserted from the payload .assert files; auto-refresh held forever
#   4. background noise off: apt-daily*, unattended-upgrades, packagekit,
#      apport, motd-news, man-db, fwupd-refresh, snapd refresh/repair timers,
#      update-notifier, e2scrub, tracker/localsearch miners
#   5. desktop: idle/screen-blank/screen-lock off, notifications off,
#      animations off, night light/location off, first-run marker
#   6. fixed display mode 1920x1080@60 on Virtual-1 via monitors.xml
#   7. bench-unsafe@snap-erofs shell extension (unsafe mode for Introspect)
#   8. firefox template profile (pre-initialised, no first-run/telemetry)
#   9. session restart + verification (GetWindows, resolution, mount state)
set -euo pipefail

DATA_LABEL=erofsdata
PAYLOAD_DIR=/mnt/data/payloads
USER_NAME=${EROFS_SNAPS_USER:-testuser}
USER_UID=1000
RUNTIME=/run/user/1000
BENCH=$EROFS_BENCH_DIR
PROFILE_BUILD=$BENCH/profile-template
HERE=$(cd "$(dirname "$0")" && pwd)

log() { printf '\n== %s\n' "$*"; }
as_user() {
	su -s /bin/bash "$USER_NAME" -c \
		"export XDG_RUNTIME_DIR=$RUNTIME DBUS_SESSION_BUS_ADDRESS=unix:path=$RUNTIME/bus; $*"
}
as_user_nobus() {
	su -s /bin/bash "$USER_NAME" -c "export XDG_RUNTIME_DIR=$RUNTIME; $*"
}
snap_rev() { snap list "$1" 2>/dev/null | awk 'NR==2{print $3}'; }

log "1. data disk"
if ! blkid -L "$DATA_LABEL" >/dev/null 2>&1; then
	mkfs.ext4 -q -F -L "$DATA_LABEL" /dev/vdb
fi
mkdir -p /mnt/data
grep -q "LABEL=$DATA_LABEL" /etc/fstab ||
	printf 'LABEL=%s /mnt/data ext4 defaults,nofail 0 2\n' "$DATA_LABEL" >>/etc/fstab
mountpoint -q /mnt/data || mount /mnt/data

log "2. tools"
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
	erofs-utils squashfs-tools xvfb xdotool mesa-utils x11-utils jq \
	gtk-update-icon-cache fontconfig >/dev/null

log "3. snaps at payload revisions"
for f in "$PAYLOAD_DIR"/*.assert; do snap ack "$f" >/dev/null; done
for spec in gnome-core26:35 gtk-common-themes:1535 mesa-2604:123 firefox:9263; do
	name=${spec%%:*} rev=${spec##*:}
	if [[ $(snap_rev "$name") == "$rev" ]]; then
		echo "   $name already at $rev"
		continue
	fi
	echo "   installing $name at $rev"
	snap install "$PAYLOAD_DIR/${name}_${rev}.snap" >/dev/null
done
snap refresh --hold
# settle any in-flight change
for _ in $(seq 1 60); do
	snap changes | tail -1 | grep -q Done && break
	sleep 2
done

log "4. background noise off"
systemctl mask --now \
	snapd.refresh.timer snapd.snap-repair.timer \
	apt-daily.timer apt-daily-upgrade.timer \
	motd-news.timer man-db.timer fwupd-refresh.timer \
	update-notifier-download.timer update-notifier-motd.timer \
	e2scrub_all.timer ua-timer.timer \
	unattended-upgrades.service packagekit.service \
	packagekit-offline-update.service apport.service >/dev/null 2>&1 || true
# Step 3b (pre-registered noise reduction 3): also mask the remaining known
# background daemons.  Units that are not installed are a no-op, so this is
# safe on images that do not ship them.
for u in fwupd.service fwupd-refresh.service gnome-software.service \
	evolution-addressbook-factory.service \
	evolution-calendar-factory.service evolution-source-registry.service \
	evolution-alarm-notify.service goa-daemon.service \
	goa-identity-service.service; do
	systemctl mask --now "$u" >/dev/null 2>&1 || true
done
printf 'APT::Periodic::Enable "0";\n' >/etc/apt/apt.conf.d/99-bench
printf 'enabled=0\n' >/etc/default/apport
# Evolution/GOA/gnome-software are *user* units (they were the units the
# Step 3b audit found still running), so they are masked in the user manager.
as_user_nobus "systemctl --user mask --now tracker-miner-fs-3.service \
	tracker-extract-3.service tracker-writeback-3.service \
	localsearch-3.service gnome-software.service \
	evolution-addressbook-factory.service \
	evolution-calendar-factory.service \
	evolution-source-registry.service evolution-alarm-notify.service \
	goa-daemon.service" >/dev/null 2>&1 || true
# record what is left running, so a later session can be compared with the
# prepared state this script produced
mkdir -p /mnt/data/prep
{
	systemctl list-units --state=running --no-legend --plain --no-pager
	echo '--- user'
	systemctl --user --machine="${USER_NAME}@.host" list-units --state=running \
		--no-legend --plain --no-pager
} >/mnt/data/prep/units-after-prep.txt 2>&1 || true

log "5. desktop settings"
as_user "gsettings set org.gnome.desktop.session idle-delay 0"
as_user "gsettings set org.gnome.desktop.screensaver lock-enabled false"
as_user "gsettings set org.gnome.desktop.screensaver idle-activation-enabled false"
as_user "gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing'"
as_user "gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-battery-type 'nothing'"
as_user "gsettings set org.gnome.desktop.notifications show-banners false"
as_user "gsettings set org.gnome.desktop.notifications show-in-lock-screen false"
as_user "gsettings set org.gnome.desktop.interface enable-animations false"
as_user "gsettings set org.gnome.settings-daemon.plugins.color night-light-enabled false"
as_user "gsettings set org.gnome.system.location enabled false"
as_user "gsettings set org.gnome.software download-updates false" || true
as_user "gsettings set org.gnome.shell welcome-dialog-last-shown-version '99.0'"
mkdir -p "/home/$USER_NAME/.config"
touch "/home/$USER_NAME/.config/gnome-initial-setup-done"
chown -R "$USER_NAME:$USER_NAME" "/home/$USER_NAME/.config"
mkdir -p "$BENCH" && chown -R "$USER_NAME:$USER_NAME" "$BENCH"
mkdir -p "/home/$USER_NAME/snap/firefox/common"
chown -R "$USER_NAME:$USER_NAME" "/home/$USER_NAME/snap"

log "6. fixed display mode 1920x1080@60 (Virtual-1, QEMU Monitor)"
cat >"/home/$USER_NAME/.config/monitors.xml" <<'EOF'
<monitors version="2">
  <configuration>
    <logicalmonitor>
      <x>0</x>
      <y>0</y>
      <scale>1</scale>
      <primary>yes</primary>
      <monitor>
        <monitorspec>
          <connector>Virtual-1</connector>
          <vendor>RHT</vendor>
          <product>QEMU Monitor</product>
          <serial>0x00000000</serial>
        </monitorspec>
        <mode>
          <width>1920</width>
          <height>1080</height>
          <rate>60.000</rate>
        </mode>
      </monitor>
    </logicalmonitor>
  </configuration>
</monitors>
EOF
chown "$USER_NAME:$USER_NAME" "/home/$USER_NAME/.config/monitors.xml"

log "7. bench-unsafe@snap-erofs extension"
ext="/home/$USER_NAME/.local/share/gnome-shell/extensions/bench-unsafe@snap-erofs"
mkdir -p "$ext"
# No session-modes key: the Ubuntu session runs gnome-shell --mode=ubuntu, and
# session-modes=["user"] makes the shell silently keep the extension disabled.
cat >"$ext/metadata.json" <<'EOF'
{"uuid":"bench-unsafe@snap-erofs","name":"bench unsafe mode","description":"sets global.context.unsafe_mode so org.gnome.Shell.Introspect.GetWindows is allowed","shell-version":["50"],"version":2}
EOF
cat >"$ext/extension.js" <<'EOF'
import {Extension} from "resource:///org/gnome/shell/extensions/extension.js";
export default class BenchUnsafe extends Extension {
    enable() {
        global.context.unsafe_mode = true;
    }
    disable() {
        global.context.unsafe_mode = false;
    }
}
EOF
chown -R "$USER_NAME:$USER_NAME" "/home/$USER_NAME/.local/share/gnome-shell"
# enable it system-wide (dconf) and for the user; the shell must be restarted
# afterwards, which the tail of this script does.
mkdir -p /etc/dconf/db/local.d
printf "[org/gnome/shell]\nenabled-extensions=['bench-unsafe@snap-erofs']\n" \
	>/etc/dconf/db/local.d/00-bench
dconf update
as_user "gsettings set org.gnome.shell enabled-extensions \"['bench-unsafe@snap-erofs']\"" ||
	as_user "gsettings set org.gnome.shell enabled-extensions [bench-unsafe@snap-erofs]"

log "8. template profile"
systemctl restart gdm
for _ in $(seq 1 90); do
	[[ -S $RUNTIME/bus ]] && as_user "gdbus call --session --dest org.gnome.Shell \
		--object-path /org/gnome/Shell/Introspect \
		--method org.gnome.Shell.Introspect.GetWindows" >/dev/null 2>&1 && break
	sleep 2
done
as_user "gdbus call --session --dest org.gnome.Shell \
	--object-path /org/gnome/Shell/Introspect \
	--method org.gnome.Shell.Introspect.GetWindows" >/dev/null ||
	{ echo "Introspect/GetWindows unavailable after restart" >&2; exit 1; }

if [[ ! -d $PROFILE_BUILD ]]; then
	mkdir -p "$PROFILE_BUILD"
	chown -R "$USER_NAME:$USER_NAME" "$PROFILE_BUILD"
	cat >"$PROFILE_BUILD/user.js" <<'EOF'
// bench template: no first-run, telemetry, update, search or network noise
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("startup.homepage_welcome_url", "");
user_pref("startup.homepage_welcome_url.additional", "");
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.aboutwelcome.screens", "");
user_pref("browser.newtabpage.enabled", false);
user_pref("browser.newtab.preload", false);
user_pref("browser.startup.page", 0);
user_pref("browser.startup.homepage", "about:blank");
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("browser.sessionstore.max_resumed_crashes", 0);
user_pref("browser.tabs.warnOnClose", false);
user_pref("browser.sessionstore.restore_on_demand", false);
user_pref("browser.laterrun.enabled", false);
user_pref("browser.messaging-system.whatsNewPanel.enabled", false);
user_pref("browser.uitour.enabled", false);
user_pref("browser.discovery.enabled", false);
user_pref("browser.promo.pin.enabled", false);
user_pref("browser.preonboarding.enabled", false);
user_pref("browser.vpn_promo.enabled", false);
user_pref("toolkit.telemetry.enabled", false);
user_pref("toolkit.telemetry.unified", false);
user_pref("toolkit.telemetry.archive.enabled", false);
user_pref("toolkit.telemetry.server", "data:,");
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("datareporting.policy.dataSubmissionPolicyBypassNotification", true);
user_pref("app.shield.optoutstudies.enabled", false);
user_pref("app.normandy.enabled", false);
user_pref("app.update.auto", false);
user_pref("app.update.enabled", false);
user_pref("app.update.background.scheduling.enabled", false);
user_pref("browser.search.suggest.enabled", false);
user_pref("browser.urlbar.suggest.searches", false);
user_pref("browser.region.network.url", "");
user_pref("browser.region.local-geocoding", false);
user_pref("network.captive-portal-service.enabled", false);
user_pref("network.connectivity-service.enabled", false);
user_pref("extensions.pocket.enabled", false);
user_pref("identity.fxaccounts.enabled", false);
user_pref("screenshots.disabled", true);
EOF
	chown "$USER_NAME:$USER_NAME" "$PROFILE_BUILD/user.js"
	echo "   initialising the template profile with one launch"
	as_user "setsid snap run firefox --new-instance --profile '$PROFILE_BUILD' \
		about:blank >/tmp/template-build.log 2>&1 </dev/null &"
	python3 "$HERE/timer-poll.py" --out /tmp/template-window.json --timeout 120 || true
	sleep 5
	pkill -u "$USER_NAME" -x firefox || true
	for _ in $(seq 1 100); do pgrep -u "$USER_NAME" -x firefox >/dev/null || break; sleep 0.2; done
	rm -rf "$PROFILE_BUILD"/{sessionstore-backups,shader-cache,startupCache,cache2,datareporting,minidumps,lock,sessionStore.js,.parentlock}
	rm -f "$PROFILE_BUILD"/prefs.js.bak
	chown -R "$USER_NAME:$USER_NAME" "$PROFILE_BUILD"
fi

log "9. verification"
echo "--- mounts (store images expected until the runner swaps them)"
for spec in firefox:9263 gnome-core26:35 gtk-common-themes:1535 mesa-2604:123; do
	p=/snap/${spec%%:*}/${spec##*:}
	printf '%-40s %s\n' "$p" "$(findmnt -no SOURCE,FSTYPE "$p" 2>/dev/null || echo 'not mounted')"
done
echo "--- resolution"
as_user "gdbus call --session --dest org.gnome.Mutter.DisplayConfig \
	--object-path /org/gnome/Mutter/DisplayConfig \
	--method org.gnome.Mutter.DisplayConfig.GetCurrentState" |
	grep -o '1920x1080@[0-9.]*' | head -1
echo "--- renderer (X11/Xvfb path)"
(Xvfb :98 -screen 0 640x480x24 -ac >/dev/null 2>&1 &) || true
sleep 1
DISPLAY=:98 glxinfo -B 2>/dev/null | grep -E 'OpenGL renderer|Device' || true
pkill -x Xvfb || true
echo "--- snap revisions"
snap list firefox gnome-core26 gtk-common-themes mesa-2604
log "10. prep-only artifacts"
rm -rf "/home/$USER_NAME/snap/firefox/common/t1" /root/.mozilla
rm -f /tmp/ff-test.log /tmp/template-build.log /tmp/template-window.json
echo
echo "prep-guest.sh finished; shut the VM down cleanly now and snapshot the"
echo "throwaway overlay as bench-prep.qcow2 (bench/README.md)."
