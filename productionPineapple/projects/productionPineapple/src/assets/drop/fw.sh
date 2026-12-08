#!/bin/sh
# productionPineapple isolation rules (okamotodesigns)
#
# Raw iptables in our own chains. We never reload fw3, because that would
# wipe Evil Portal's raw rules. The drop server re-runs "up" every 15 s, and
# the uci firewall include re-runs it after any fw3 reload, so the rules
# can't silently go missing.
#
#   fw.sh up     add rules (idempotent)
#   fw.sh down   remove rules

IF=br-waihona
IP=10.66.0.1

ipt() { iptables -w "$@" 2>/dev/null; }
ip6t() { ip6tables -w "$@" 2>/dev/null; }

up() {
    # filter: drop clients can't forward anywhere, and nothing forwards to them
    ipt -N waihona_fwd
    ipt -C waihona_fwd -j REJECT || ipt -A waihona_fwd -j REJECT
    ipt -C FORWARD -i $IF -j waihona_fwd || ipt -I FORWARD 1 -i $IF -j waihona_fwd
    ipt -C FORWARD -o $IF -j waihona_fwd || ipt -I FORWARD 1 -o $IF -j waihona_fwd

    # filter: drop clients may only reach DHCP, our DNS and our web server
    if ! ipt -C waihona_in -p tcp -j REJECT --reject-with tcp-reset; then
        ipt -N waihona_in
        ipt -F waihona_in
        ipt -A waihona_in -p udp --dport 67 -j ACCEPT
        ipt -A waihona_in -p udp --dport 5353 -j ACCEPT
        ipt -A waihona_in -p tcp --dport 8080 -j ACCEPT
        ipt -A waihona_in -p icmp -j ACCEPT
        # TCP gets an instant reset (HTTPS probes, apps) so clients fail fast
        # and fall back to plain http instead of hanging
        ipt -A waihona_in -p tcp -j REJECT --reject-with tcp-reset
        ipt -A waihona_in -j REJECT
    fi
    ipt -C INPUT -i $IF -j waihona_in || ipt -I INPUT 1 -i $IF -j waihona_in

    # nat: all DNS and all port-80 traffic from drop clients lands on us
    if ! ipt -t nat -C waihona_pre -p tcp --dport 80 -j DNAT --to-destination $IP:8080; then
        ipt -t nat -N waihona_pre
        ipt -t nat -F waihona_pre
        ipt -t nat -A waihona_pre -p udp --dport 53 -j DNAT --to-destination $IP:5353
        ipt -t nat -A waihona_pre -p tcp --dport 80 -j DNAT --to-destination $IP:8080
    fi
    ipt -t nat -C PREROUTING -i $IF -j waihona_pre || ipt -t nat -I PREROUTING 1 -i $IF -j waihona_pre

    # IPv6: belt and braces, no forwarding either way
    ip6t -C FORWARD -i $IF -j REJECT || ip6t -I FORWARD 1 -i $IF -j REJECT
    ip6t -C FORWARD -o $IF -j REJECT || ip6t -I FORWARD 1 -o $IF -j REJECT
    return 0
}

down() {
    while ipt -D FORWARD -i $IF -j waihona_fwd; do :; done
    while ipt -D FORWARD -o $IF -j waihona_fwd; do :; done
    while ipt -D INPUT -i $IF -j waihona_in; do :; done
    while ipt -t nat -D PREROUTING -i $IF -j waihona_pre; do :; done
    while ip6t -D FORWARD -i $IF -j REJECT; do :; done
    while ip6t -D FORWARD -o $IF -j REJECT; do :; done
    for c in waihona_fwd waihona_in; do ipt -F $c; ipt -X $c; done
    ipt -t nat -F waihona_pre; ipt -t nat -X waihona_pre
    return 0
}

case "$1" in
    up) up ;;
    down) down ;;
    *)
        # called as a fw3 include: only re-assert if the drop is live
        [ -e /sys/class/net/$IF ] && up
        ;;
esac
