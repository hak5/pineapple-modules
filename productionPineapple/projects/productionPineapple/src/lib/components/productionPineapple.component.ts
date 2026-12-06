import { Component, OnDestroy, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';

@Component({
    selector: 'lib-productionPineapple',
    templateUrl: 'productionPineapple.component.html',
    styleUrls: ['productionPineapple.component.css'],
})
export class productionPineappleComponent implements OnInit, OnDestroy {

    public config: any = {};
    public status: any = {};
    public message = '';
    public error = '';
    public busy = false;
    public wipeLibrary = false;
    public confirmWipe = false;
    public showPass = false;
    public waitingFor = '';
    public expiries = [
        { value: 'never', label: 'Never' },
        { value: '1h', label: '1 hour' },
        { value: '1d', label: '1 day' },
        { value: '1w', label: '1 week' },
    ];
    private timer: any;

    constructor(private API: ApiService) { }

    private call(payload: any, done: (r: any) => void): void {
        this.API.request(Object.assign({ module: 'productionPineapple' }, payload), (r) => {
            if (r && r.error !== undefined) {
                this.error = r.error;
                this.busy = false;
                return;
            }
            done(r);
        });
    }

    size(n: number): string {
        if (!n && n !== 0) { return '?'; }
        const u = ['B', 'KB', 'MB', 'GB', 'TB'];
        let i = 0;
        while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
        return (i ? n.toFixed(1) : n) + ' ' + u[i];
    }

    pct(): number {
        const s = this.status.status || {};
        return s.cap ? Math.min(100, (s.used / s.cap) * 100) : 0;
    }

    loadStatus(): void {
        this.call({ action: 'get_status' }, (r) => {
            this.status = r;
            const job = r.job;
            if (!this.waitingFor && job && job.state === 'running') {
                // panel opened (or reloaded) while a job is in flight
                this.waitingFor = job.job;
                this.busy = true;
                this.message = 'Working on it. Radio0 is restarting.';
                this.setPoll(2000);
            }
            if (this.waitingFor && job && job.job === this.waitingFor && job.state !== 'running') {
                this.waitingFor = '';
                this.busy = false;
                if (job.state === 'done') { this.message = job.message; } else { this.message = ''; this.error = job.message; }
                this.setPoll(5000);
            }
        });
    }

    loadConfig(): void {
        this.call({ action: 'get_config' }, (r) => this.config = r);
    }

    // Network jobs run in the background on the Pineapple (they outlast the
    // API's request timeout); the module answers with {job, state} and we poll.
    private handle(r: any, workingText: string): void {
        if (r && r.job) {
            this.waitingFor = r.job;
            this.message = workingText;
            this.setPoll(2000);
            return;
        }
        this.busy = false;
        this.message = r;
        this.loadStatus();
    }

    private setPoll(ms: number): void {
        clearInterval(this.timer);
        this.timer = setInterval(() => this.loadStatus(), ms);
    }

    save(): void {
        this.busy = true; this.error = ''; this.message = '';
        this.call({ action: 'save_config', config: this.config }, (r) => {
            if (this.config.admin_password) { this.config.admin_password = ''; this.config.admin_password_set = true; }
            this.handle(r, 'Applying. Radio0 restarts, so the management AP blinks for a few seconds.');
        });
    }

    start(): void {
        this.busy = true; this.error = ''; this.message = '';
        this.call({ action: 'save_config', config: this.config }, () => {
            this.config.admin_password = '';
            this.call({ action: 'start' }, (r) =>
                this.handle(r, 'Bringing the drop up. Radio0 restarts, so the management AP blinks for a few seconds.'));
        });
    }

    stop(): void {
        this.busy = true; this.error = ''; this.message = '';
        this.call({ action: 'stop' }, (r) =>
            this.handle(r, 'Taking the drop down. Radio0 restarts, so the management AP blinks for a few seconds.'));
    }

    wipe(): void {
        if (!this.confirmWipe) { this.confirmWipe = true; return; }
        this.confirmWipe = false;
        this.busy = true; this.error = ''; this.message = '';
        this.call({ action: 'wipe', library: this.wipeLibrary, shred: !!this.config.shred }, (r) => {
            this.busy = false;
            this.message = `Wiped ${r.deleted} drops${r.library ? ' and the library' : ''}` +
                (r.shred ? '. Shredding is finishing in the background.' : '.');
            this.loadStatus();
        });
    }

    toggleButton(on: boolean): void {
        this.call({ action: 'bind_button', enabled: on }, (r) => {
            this.message = r; this.loadStatus();
        });
    }

    openAdmin(): void {
        window.open(this.status.admin_url, '_blank', 'noopener');
    }

    ngOnInit(): void {
        this.loadConfig();
        this.loadStatus();
        this.timer = setInterval(() => this.loadStatus(), 5000);
    }

    ngOnDestroy(): void {
        clearInterval(this.timer);
    }
}
