# productionPineapple

A local-only, PirateBox-style file drop that runs as a module on the WiFi Pineapple Mark VII (firmware 2.x). By okamotodesigns.

Its main job is a show-day file depot: at a venue with no internet, power up the Pineapple and the crew grabs showfiles, patch sheets, Lightwright exports and content from it at FOH.

## What it does

- **Drop:** anyone on the drop SSID can upload and download, with no accounts. Whoever uploads a file can delete it from the same phone (a per-upload delete key, stored hashed on the box).
- **Self-destructing files:** an expiry per upload (1 h, 1 d, 1 w) or delete after the first download.
- **PIN drops:** an upload gets a 6-digit code and is hidden from the list. Pickups are rate-limited, 6 tries per 10 minutes per client.
- **Library shelf:** a read-only section that only the admin can stock.
  - It always carries this README and TROUBLESHOOTING.md in a `productionPineapple docs` folder, shipped inside the module (`assets/drop/docs/`, copied in by `build.sh`). That way the repair guide is on the box at a venue with no internet.
  - Library wipes don't touch them, and they don't count against the cap.
  - Drop clients see them in Private mode only, because they describe the admin port and firewall layout. The admin page always shows them.
- **In-browser playback:** audio, video and images play in the page, using HTTP range requests.
- **Image board and shoutbox.** The board opens with a pinned guide to every tab, editable in the panel.
- **Panic wipe:** from the panel (two-step confirm), the admin page (confirm dialog), or (opt-in) a short press of the hardware button (no confirm, by design).
  - **Shred switch:** files are moved into a hidden `.shred/` quarantine instantly, so they vanish from the drop. Then they're overwritten with random data, synced and deleted in the background. If the power is cut mid-shred, it resumes when the server next starts.
  - Shred beats undelete tools (PhotoRec, Recuva). Flash wear-levelling means it can't beat chip-off forensics; only encryption at rest does (v2).
- **Share tab:** everyone on the drop sees both QR codes (join the Wi-Fi, open the drop) and can print them or pass them phone to phone.
- **Admin tab:** password login right on the drop page (set the password in the panel). Stock the library, delete anything, panic wipe. Off in Public mode unless you allow it. Wrong passwords get rickrolled.
- **Public / Private switch:**
  - Public: an open SSID.
  - Private: a WPA2 SSID.
  - In both modes every DNS name resolves to the drop, so phones pop up the drop page the moment they join (a captive portal). The OS connectivity-check names get `192.0.2.1` instead, because newer Android won't probe a check name that resolves to a private address; port 80 to any address is DNAT'd to the drop, so the probe still lands here.
  - The Share tab shows two QR codes: one joins the Wi-Fi (passphrase included), the other opens `http://drop.lan` for phones that only show a "sign in to network" notification.

## How it's wired

| Piece | Where |
|---|---|
| Panel (Angular 9 library, Hak5 module format) | `projects/productionPineapple/src/lib` |
| Control backend (Hak5 `pineapple` Python lib) | `projects/productionPineapple/src/module.py` |
| Drop server (stdlib Python 3.9, no deps) | `src/assets/drop/server.py` |
| Network up/down (uci) | `src/assets/drop/net.sh` |
| Isolation rules (raw iptables, own chains) | `src/assets/drop/fw.sh` |
| procd service, installed to `/etc/init.d/productionpineapple` | `src/assets/drop/init.sh` |
| Panic wipe (used by the panel and the button) | `src/assets/drop/wipe.py` |
| Drop web page (plain JS) | `src/assets/drop/www/` (`vendor/qrcode.js` is qrcode-generator 1.4.4, MIT) |

**The drop gets its own network, named `waihona`** (Hawaiian: a storehouse or depository, as in *waihona puke*, library). Every uci section, the bridge, the SSID interface and the iptables chains carry that name:
- Bridge `br-waihona`, 10.66.0.1/24, served by SSID interface `waihona0` on radio0, with client isolation on.
- dnsmasq hands out leases (`dhcp.waihona`).
- `fw.sh` DNATs udp/53 to the drop's DNS on :5353 and tcp/80 to the drop web server on :8080.
- Drop clients can reach only DHCP, DNS and :8080. Forwarding in or out of `br-waihona` is rejected (IPv4 and IPv6), so they can never reach the upstream link, br-lan, or the management AP.

**It never reloads fw3.** Evil Portal keeps raw iptables rules that an fw3 reload would wipe. The drop server re-asserts its own rules every 15 seconds, and a uci firewall include (`firewall.waihona`) re-runs `fw.sh` after anyone else's fw3 reload.

**Admin page:** `http://172.16.42.1:8088/?token=…` on the management LAN. The panel's "Open drop admin" button carries the token, which gets swapped for an HttpOnly cookie.

**Storage:**
- If a USB stick is mounted (`/dev/sd*` on `/usb`, where the Mark VII's hotplug puts it, or on `/mnt/*`), new uploads go to `<mount>/productionPineapple/`. Panic wipe and shred cover the stick too.
- Otherwise they go to `/root/.productionPineapple/drop` on the eMMC. The cap there is `internal_cap_mb` (default 1024), and the drop always leaves 400 MB of the overlay free.
- Files on both stores are listed together.
- Library tip: put files in `productionPineapple/library/` on the USB stick and they show up on the shelf. That works from a laptop only if the stick is FAT32 or NTFS; Windows and macOS can't read an ext4 stick, so load an ext4 library through the admin page (it takes whole folders).

**State:** `/root/.productionPineapple/` holds `config.json` (mode 600, includes the admin token and Wi-Fi passphrase), `live` (desired state), `shout.json` and `board.json`. Runtime status is in `/tmp/productionPineapple.status.json`.

**No request logs, by design.** The server only keeps anonymous counters.

## Build and install

```bash
npm install --legacy-peer-deps      # once
./build.sh package                  # -> productionPineapple-<ver>.tar.gz
./build.sh copy                     # scp to the Pineapple (ssh host "pineapple")
```

Building on Node 26 works: `build.sh` sets `NODE_OPTIONS=--openssl-legacy-provider`. The test and lint packages from Hak5's template were removed because their peer deps conflict and a module build doesn't need them.

After copying, open Modules > productionPineapple in the Pineapple UI. The first **Start drop** installs `/etc/init.d/productionpineapple`.

## Uninstall

Stop the drop in the panel (this removes every `waihona` uci section and iptables rule). Then:

```sh
/etc/init.d/productionpineapple disable; rm /etc/init.d/productionpineapple
rm -rf /pineapple/modules/productionPineapple /root/.productionPineapple
```

If you turned on the button binding, turn it off first so the original `/etc/pineapple/button_script` is restored.

See TROUBLESHOOTING.md when something breaks.
