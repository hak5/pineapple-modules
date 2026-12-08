#!/bin/sh
# productionPineapple background jobs (okamotodesigns)
#
#   job.sh start | stop | apply
#
# Rebuilding radio0 takes 10-30 s, longer than the Pineapple API will wait on
# a module request (that caused false "errors" in the panel). So
# module.py launches this detached and the panel polls the result file.

HERE=$(dirname "$(readlink -f "$0")")
STATE=/root/.productionPineapple
INIT=/etc/init.d/productionpineapple
RESULT=/tmp/productionPineapple.job.json
JOB="$1"

result() {   # result <state> <message>
    MSG=$(printf '%s' "$2" | tr '\n\t"\\' '    ' | tr -d '\000-\037' | cut -c1-400)
    printf '{"job":"%s","state":"%s","message":"%s","pid":%s,"t":%s}\n' "$JOB" "$1" "$MSG" "$$" "$(date +%s)" > "$RESULT.tmp"
    mv "$RESULT.tmp" "$RESULT"
}

server_up() {
    for i in $(seq 1 40); do
        pgrep -f "productionPineapple/assets/drop/server.py" >/dev/null && netstat -tln | grep -q "10.66.0.1:8080" && return 0
        sleep 1
    done
    return 1
}

result running "Working"

case "$JOB" in
    start)
        ERR=$(sh "$HERE/net.sh" up 2>&1 >/dev/null)
        if [ $? -ne 0 ]; then
            rm -f "$STATE/live"
            result failed "The drop failed to start: $ERR"
            exit 1
        fi
        touch "$STATE/live"
        $INIT start >/dev/null 2>&1
        if server_up; then
            result done "The drop is live."
        else
            rm -f "$STATE/live"
            $INIT stop >/dev/null 2>&1
            sh "$HERE/net.sh" down >/dev/null 2>&1
            result failed "The network came up but the drop server did not start. Check logread."
        fi
        ;;
    stop)
        rm -f "$STATE/live"
        $INIT stop >/dev/null 2>&1
        # init's service_stopped hook normally tears the network down; make sure
        uci -q get wireless.waihona >/dev/null && sh "$HERE/net.sh" down >/dev/null 2>&1
        if pgrep -f "productionPineapple/assets/drop/server.py" >/dev/null; then
            result failed "The drop server is still running."
        elif uci -q get wireless.waihona >/dev/null; then
            result failed "The drop network is still configured. Run net.sh down."
        else
            result done "The drop is down."
        fi
        ;;
    apply)
        ERR=$(sh "$HERE/net.sh" up 2>&1 >/dev/null)
        if [ $? -ne 0 ]; then
            result failed "Saved, but the network did not apply: $ERR"
            exit 1
        fi
        $INIT restart >/dev/null 2>&1
        if server_up; then
            result done "Saved and applied."
        else
            result failed "Saved, but the drop server did not come back."
        fi
        ;;
    *)
        result failed "unknown job $JOB"
        ;;
esac
