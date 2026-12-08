#!/bin/sh
# productionPineapple network setup (okamotodesigns)
#
#   net.sh up     create the drop network, SSID, DHCP pool and isolation rules
#   net.sh down   remove all of it
#
# Everything we add to uci is named waihona* so "down" can find it again.
# Never touches br-lan, the management AP, PineAP's open AP, or fw3.

HERE=$(dirname "$(readlink -f "$0")")
CFG=/root/.productionPineapple/config.json
MAX_VAPS=4   # radio0: #{managed, AP, ...} <= 4 (iw list)

get() { jsonfilter -i "$CFG" -e "@.$1" 2>/dev/null; }

up() {
    MODE=$(get mode); [ -n "$MODE" ] || MODE=private
    SSID=$(get ssid); [ -n "$SSID" ] || SSID=productionPineapple
    KEY=$(get passphrase)

    if [ "$MODE" = "private" ] && [ ${#KEY} -lt 8 ]; then
        echo "private mode needs a passphrase of 8+ characters" >&2
        return 2
    fi

    # radio0 can only hold MAX_VAPS interfaces; count the ones already up
    USED=0
    for s in $(uci -q show wireless | sed -n "s/^wireless\.\([^.=]*\)=wifi-iface$/\1/p"); do
        [ "$s" = "waihona" ] && continue
        [ "$(uci -q get wireless.$s.device)" = "radio0" ] || continue
        [ "$(uci -q get wireless.$s.disabled)" = "1" ] && continue
        USED=$((USED + 1))
    done
    if [ $USED -ge $MAX_VAPS ]; then
        echo "radio0 already has $USED interfaces up (max $MAX_VAPS); disable one first" >&2
        return 3
    fi

    # Every Pineapple VAP has a fixed macaddr; ours must too, or hostapd sees a
    # duplicate BSSID and refuses to start ALL of radio0.
    # Follow Hak5's scheme: same tail as radio0's first AP, first octet 0a
    # (locally administered). Refuse to start if that collides with anything.
    BASE=""
    for s in $(uci -q show wireless | sed -n "s/^wireless\.\([^.=]*\)=wifi-iface$/\1/p"); do
        [ "$s" = "waihona" ] && continue
        [ "$(uci -q get wireless.$s.device)" = "radio0" ] || continue
        BASE=$(uci -q get wireless.$s.macaddr) && [ -n "$BASE" ] && break
    done
    [ -n "$BASE" ] || BASE=$(cat /sys/class/net/wlan0/address 2>/dev/null)
    MAC="0a:$(echo "$BASE" | cut -d: -f2-6 | tr A-F a-f)"
    if [ ${#MAC} -ne 17 ]; then
        echo "could not work out a MAC for the drop SSID" >&2
        return 4
    fi
    if uci -q show wireless | grep -v "^wireless.waihona\." | grep -qi "macaddr='$MAC'"; then
        echo "MAC $MAC is already used by another SSID" >&2
        return 4
    fi

    uci -q batch <<EOF
set network.waihona_dev=device
set network.waihona_dev.name='br-waihona'
set network.waihona_dev.type='bridge'
set network.waihona_dev.bridge_empty='1'
set network.waihona=interface
set network.waihona.device='br-waihona'
set network.waihona.proto='static'
set network.waihona.ipaddr='10.66.0.1'
set network.waihona.netmask='255.255.255.0'
set dhcp.waihona=dhcp
set dhcp.waihona.interface='waihona'
set dhcp.waihona.start='10'
set dhcp.waihona.limit='200'
set dhcp.waihona.leasetime='1h'
set dhcp.waihona.dhcpv6='disabled'
set dhcp.waihona.ra='disabled'
set wireless.waihona=wifi-iface
set wireless.waihona.device='radio0'
set wireless.waihona.mode='ap'
set wireless.waihona.network='waihona'
set wireless.waihona.ifname='waihona0'
set wireless.waihona.isolate='1'
set wireless.waihona.disabled='0'
set firewall.waihona=include
set firewall.waihona.path='$HERE/fw.sh'
set firewall.waihona.type='script'
set firewall.waihona.reload='1'
EOF
    uci set wireless.waihona.ssid="$SSID"
    uci set wireless.waihona.macaddr="$MAC"
    if [ "$MODE" = "private" ]; then
        uci set wireless.waihona.encryption='psk2+ccmp'
        uci set wireless.waihona.key="$KEY"
    else
        uci set wireless.waihona.encryption='none'
        uci -q delete wireless.waihona.key
    fi
    uci commit network; uci commit dhcp; uci commit wireless; uci commit firewall

    ubus call network reload
    # bring the bridge up before the AP joins it
    for i in 1 2 3 4 5 6 7 8 9 10; do
        ip -4 addr show br-waihona 2>/dev/null | grep -q 10.66.0.1 && break
        sleep 1
    done
    wifi up radio0

    # Safety net: if hostapd didn't bring our SSID up, radio0 may be down for
    # everyone (management AP included). Undo everything rather than strand it.
    OK=0
    for i in $(seq 1 20); do
        iw dev waihona0 info 2>/dev/null | grep -qF "ssid $SSID" && { OK=1; break; }
        sleep 1
    done
    if [ $OK -ne 1 ]; then
        echo "the drop SSID did not come up; rolled back so radio0 recovers" >&2
        logread | grep -iE "hostapd|radio0" | tail -5 >&2
        down
        return 5
    fi

    /etc/init.d/dnsmasq reload
    sh "$HERE/fw.sh" up
    return 0
}

down() {
    sh "$HERE/fw.sh" down
    for s in wireless.waihona dhcp.waihona network.waihona network.waihona_dev firewall.waihona; do
        uci -q delete $s
    done
    uci commit network; uci commit dhcp; uci commit wireless; uci commit firewall
    wifi up radio0
    ubus call network reload
    /etc/init.d/dnsmasq reload
    return 0
}

case "$1" in
    up) up ;;
    down) down ;;
    *) echo "usage: $0 up|down" >&2; exit 1 ;;
esac
