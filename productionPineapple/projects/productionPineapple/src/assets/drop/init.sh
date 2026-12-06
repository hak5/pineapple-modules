#!/bin/sh /etc/rc.common
# productionPineapple drop service (okamotodesigns)
# Installed to /etc/init.d/productionpineapple by module.py.
#
# Runs the drop server under procd. The network (net.sh) is brought up by
# job.sh when started from the panel, or by boot() after a reboot.
# The drop is live only while /root/.productionPineapple/live exists;
# at boot it comes back only if autostart is on, otherwise boot cleans up.

START=99
STOP=10
USE_PROCD=1

DROP=/pineapple/modules/productionPineapple/assets/drop
STATE=/root/.productionPineapple
CFG=$STATE/config.json

boot() {
    if [ "$(jsonfilter -i $CFG -e '@.autostart' 2>/dev/null)" = "true" ] && [ -e $STATE/live ]; then
        sh $DROP/net.sh up && start || { rm -f $STATE/live; sh $DROP/net.sh down >/dev/null 2>&1; }
    else
        rm -f $STATE/live
        sh $DROP/net.sh down >/dev/null 2>&1
    fi
}

start_service() {
    [ -e $STATE/live ] || return 0
    procd_open_instance
    procd_set_param command /usr/bin/python3 $DROP/server.py
    procd_set_param respawn 3600 5 0
    procd_close_instance
}

stop_service() {
    rm -f /tmp/productionPineapple.status.json
}

service_stopped() {
    [ -e $STATE/live ] || sh $DROP/net.sh down >/dev/null 2>&1
}
