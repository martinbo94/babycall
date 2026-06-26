#!/usr/bin/env python3
"""
Pi load probe — samples system + per-process CPU, memory, temperature and
throttle state over a window. Used to compare babycall load with 1 vs 2 cameras.

Run ON THE PI while a consumer (browser/ffprobe) is actively pulling the
stream(s), so the lazy go2rtc producers are running.

  python3 load_probe.py --duration 30

Reports, averaged over the window:
  - system CPU busy% (across all cores, 0-100)
  - per-process CPU% (top-style, 0 .. ncpu*100) for rpicam-vid / ffmpeg / go2rtc
  - process RSS (MB)
  - SoC temperature (max) and throttle flags
"""
import argparse, glob, os, statistics, subprocess, sys, time

CLK = os.sysconf("SC_CLK_TCK")
NCPU = os.cpu_count() or 4
NAMES = ("rpicam-vid", "ffmpeg", "go2rtc")


def read_total():
    with open("/proc/stat") as f:
        v = list(map(int, f.readline().split()[1:]))
    return sum(v), v[3] + v[4]  # total, idle+iowait


def pids_by_name():
    out = {}
    for d in glob.glob("/proc/[0-9]*"):
        try:
            comm = open(f"{d}/comm").read().strip()
        except OSError:
            continue
        if comm in NAMES:
            out.setdefault(comm, []).append(int(os.path.basename(d)))
    return out


def proc_jiffies(pid):
    try:
        data = open(f"/proc/{pid}/stat").read()
    except OSError:
        return None
    fields = data[data.rfind(")") + 2:].split()  # after comm; fields[0]=state
    return int(fields[11]) + int(fields[12])      # utime + stime


def proc_rss_mb(pid):
    try:
        for line in open(f"/proc/{pid}/status"):
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


def temp_c():
    try:
        return int(open("/sys/class/thermal/thermal_zone0/temp").read()) / 1000.0
    except OSError:
        return None


def throttled():
    try:
        return subprocess.check_output(["vcgencmd", "get_throttled"], text=True).strip()
    except Exception:
        return "n/a"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=30)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--label", default="")
    args = ap.parse_args()

    sys_busy, temps = [], []
    proc_cpu = {n: [] for n in NAMES}
    proc_rss = {n: [] for n in NAMES}

    t_end = time.time() + args.duration
    prev_total = read_total()
    prev_pj = {pid: proc_jiffies(pid) for ps in pids_by_name().values() for pid in ps}
    t0 = time.time()

    while time.time() < t_end:
        time.sleep(args.interval)
        dt = time.time() - t0
        t0 = time.time()

        total, idle = read_total()
        dtot = total - prev_total[0]
        didle = idle - prev_total[1]
        prev_total = (total, idle)
        if dtot > 0:
            sys_busy.append(100.0 * (1 - didle / dtot))

        cur = pids_by_name()
        cur_pj = {pid: proc_jiffies(pid) for ps in cur.values() for pid in ps}
        for name, ps in cur.items():
            cpu = 0.0
            rss = 0.0
            for pid in ps:
                pj, pp = cur_pj.get(pid), prev_pj.get(pid)
                if pj is not None and pp is not None and dt > 0:
                    cpu += (pj - pp) / CLK / dt * 100.0
                rss += proc_rss_mb(pid)
            proc_cpu[name].append(cpu)
            proc_rss[name].append(rss)
        prev_pj = cur_pj

        t = temp_c()
        if t is not None:
            temps.append(t)

    def avg(x):
        return statistics.mean(x) if x else 0.0

    print(f"=== load_probe {args.label} (n={len(sys_busy)} samples over ~{args.duration:.0f}s, {NCPU} cores) ===")
    print(f"system CPU busy:   avg {avg(sys_busy):5.1f}%   peak {max(sys_busy) if sys_busy else 0:5.1f}%   (0-100 across all cores)")
    for n in NAMES:
        if any(proc_cpu[n]):
            print(f"  {n:<12} CPU avg {avg(proc_cpu[n]):6.1f}%  peak {max(proc_cpu[n]):6.1f}%  (of 1 core; max {NCPU*100}%)   RSS avg {avg(proc_rss[n]):5.0f} MB")
        else:
            print(f"  {n:<12} not running")
    if temps:
        print(f"SoC temperature:   avg {avg(temps):4.1f}C   max {max(temps):4.1f}C")
    print(f"throttle flags:    {throttled()}   (0x0 = never throttled)")


if __name__ == "__main__":
    main()
