# productionPineapple troubleshooting

All commands run on the Pineapple (`ssh pineapple`) unless noted.

## First look

```sh
/etc/init.d/productionpineapple status
cat /tmp/productionPineapple.status.json        # janitor heartbeat, refreshed every 15 s
ls /root/.productionPineapple/live              # exists = drop is supposed to be up
pgrep -f assets/drop/server.py
logread | grep -iE 'productionpineapple|waihona' | tail -30
```

## Start fails / "The drop failed to start"

- **Private mode needs an 8 to 63 character passphrase.** `net.sh` refuses to run without one.
- **"radio0 already has N interfaces up":** radio0 allows at most 4 AP/client interfaces (`iw list`). Disable one SSID (for example the Enterprise AP) and retry.
- **Run the steps by hand to see the real error:**
  ```sh
  sh /pineapple/modules/productionPineapple/assets/drop/net.sh up; echo rc=$?
  python3 /pineapple/modules/productionPineapple/assets/drop/server.py   # Ctrl-C to stop
  ```
- **Startup is slow.** Python on the 580 MHz MIPS takes about 5 seconds to bind. Anything testing it has to wait for the port, not just sleep briefly.

## Starting the drop knocked the management AP off the air

- **Cause (fixed in 1.1):** two SSIDs on radio0 shared a BSSID. hostapd logs `Duplicate BSSID` and refuses to start the whole radio.
- Every Pineapple SSID carries a fixed `macaddr`. `net.sh` gives the drop `0a:` plus the tail of radio0's first AP (for example `0a:13:37:a8:db:8a`) and refuses to start if that's taken.
- If the drop SSID doesn't come up within 20 seconds, `net.sh` rolls itself back so radio0 recovers. Check `logread | grep -i hostapd`.
- **Manual recovery:** `sh .../net.sh down`. If it's still broken, remove any leftover `waihona` sections with `uci show | grep waihona`, then `wifi up radio0`.

## Panel shows an error on Start / Stop / Save

- Since v1.2.0, network changes run as a background job (`assets/drop/job.sh`) because they take 10 to 30 seconds. That's longer than the Pineapple API waits for a module reply, which caused false errors and `Broken pipe` in `/tmp/modules/productionPineapple.log` before v1.2.0.
- The job's result is in `/tmp/productionPineapple.job.json`, and the panel polls it. Its `message` is the real error.
- **`/pineapple/modules` is a symlink to `/pineapple/ui/modules`.** Never match processes on a resolved path. Use `pgrep -f productionPineapple/assets/drop/server.py`.
- **Busybox `ps w` truncates long command lines.** A running `job.sh` can look absent. Check the PID with `ls /proc/<pid>` instead.

## Phones join but the page doesn't load

- Check that `ip addr show br-waihona` shows `10.66.0.1/24`. If it's missing, `ubus call network reload`.
- Check that `iptables -t nat -L waihona_pre -n` has the DNAT rules for :53 and :80. If not, run `sh .../fw.sh up`.
- The phone may be using private DNS (Android "Private DNS", iCloud Private Relay). Tell people to open `http://10.66.0.1`.
- **Chrome asks for "local network" access** (a "connect to devices on your local network / nearby devices" prompt). Until it's allowed, drop.lan won't load in Chrome. Tap Allow (once per phone), or use Firefox or Samsung Internet. Confirmed on Android 17: it's an Android permission Chrome asks for, so nothing on the Pineapple can skip it.
- **No "Sign in to network" and no pop-up (fixed in v1.6.2).** Newer Android skips its plain-HTTP connectivity probe when the probe name resolves to a private address, so it files the network as "no internet" instead of a sign-in network. The drop now answers the OS check names (`PROBE_NAMES` in `server.py`: connectivitycheck.gstatic.com, captive.apple.com, msftconnecttest and friends) with `192.0.2.1` (TEST-NET-1, never a real host). The probe goes out, `fw.sh` DNATs it to the drop, and it gets the 302. Some phones open the pop-up by themselves; others show "Sign in" under the network or in the notification shade, and tapping it opens the drop.
- Apps hammer the drop on HTTPS (port 443). That's expected, and the drop answers with an instant TCP reset so they give up fast.
- **On iOS in Public mode, downloads fail in the pop-up sheet.** Apple's captive-portal mini-browser can't save files. The page shows a hint; open `http://drop.lan` in Safari instead.
- **On Android, the upload box does nothing in the "Sign in to network" pop-up (handled in v1.6.3).** That pop-up is a bare WebView with no file chooser, so tapping the box can't open one. The drop spots it (`; wv)` in the user agent), hides the upload box and the board's picture picker, and shows the drop's address with a Copy link button to open in Chrome or Firefox. Browsing and downloads still work in the pop-up.
- **Chrome shows an old copy of the drop, or can't reach it, while the pop-up works.** The Wi-Fi has no internet, so Android keeps mobile data as the default route and the browser's requests never reach the box (nothing from the phone shows up in `/proc/net/nf_conntrack`); Chrome then shows its saved copy of the page. Turn mobile data off and reload. The pop-up's upload notice says this too (v1.6.3).

## Drop clients can reach the internet (they must not)

```sh
iptables -L FORWARD -n --line-numbers | head     # waihona_fwd jumps must be at the top
uci show firewall.waihona                          # the include that re-asserts after fw3 reloads
```

The janitor puts the rules back within 15 seconds. To force it now: `sh .../fw.sh up`.

## Evil Portal stopped working after using the drop

Something reloaded fw3, which wipes Evil Portal's raw rules. productionPineapple never does that itself. Restart Evil Portal from its own module page.

## "The drop is full" but there's space

- **On internal storage**, the cap is `min(internal_cap_mb, used + overlay free − 400 MB)`. Check with `df -h /overlay`.
- **On USB**, the drop keeps 64 MB free on the stick.
- **The USB stick isn't detected:** `cat /proc/mounts | grep /dev/sd`. The Mark VII's hotplug script (`/etc/hotplug.d/block/20-usb`) mounts any stick at `/usb`; the drop also accepts `/mnt/*`. The installed drivers are vfat (FAT32), ntfs and ext4. **exFAT is not installed.** FAT32 caps each file at 4 GB, so for big media files format the stick ext4 on the Pineapple: `umount /usb; mkfs.ext4 -F -L waihona -m 0 /dev/sda1; mount /dev/sda1 /usb` (erases the stick; the "NTFS signature is missing" line during mount is harmless). An ext4 stick can't be read on Windows or macOS.

## Panic button

- When bound, a short press of the hardware button runs `wipe.py` (the LED blinks red, then goes solid blue). The original script is saved at `/root/.productionPineapple/button_script.orig`.
- The button follows the panel's **Shred on every wipe** setting.
- If a shred got interrupted, there's a `.shred/` folder left in a storage root. The server finishes it on start, or run `python3 .../wipe.py --resume`.
- **Holding the button 6+ seconds is Hak5 firmware behavior** (`/etc/rc.button/reset`): it resets the root password to the factory default and reboots. The module can't change that.

## Drop admin login (Admin tab on the drop page)

- **No Admin tab on the drop?** It needs three things: "Admin tab on the drop page" on in the panel, a password set there, and Private mode (or "Allow drop admin in Public mode").
- **How it works:** challenge-response over plain HTTP. The device stores only `sha256(salt + password)`. The phone hashes a one-use code with it, so the password never crosses the air and a sniffed login can't be replayed. Sessions last 12 hours, live in memory, and end when the drop restarts.
- **Every wrong password gets rickrolled:** a full-screen "Never gonna let you in" gag, or the panel's **Wrong-password clip** (a library path) if one is set. A missing or out-of-library path falls back to the gag. The 6th try in 10 minutes locks them out on the roll screen.
- **"too many tries, wait 10 minutes":** 5 login attempts per phone per 10 minutes.
- **Forgot the password:** set a new one in the panel. Saving restarts the drop server, which logs everyone out.
- **Limits:** someone who sniffs a login could still try to brute-force the password offline, so use a real one. On an open (Public) network a live session cookie can be stolen, which is why drop admin is off in Public mode by default.

## Admin page says "admin token required"

Open it from the panel's **Open drop admin** button, which carries the token. To get a new token, delete `admin_token` from `/root/.productionPineapple/config.json`, then stop and start the drop.

## Rebuild / redeploy (on the laptop)

```bash
cd productionPineapple
./build.sh copy
ssh pineapple /etc/init.d/productionpineapple restart
```

## Nuke everything back to stock

```sh
rm -f /root/.productionPineapple/live
/etc/init.d/productionpineapple stop
sh /pineapple/modules/productionPineapple/assets/drop/net.sh down
```
