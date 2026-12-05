// Synchronous adapter to the Qt serial owner. No second serial handle or I/O thread.
use std::{cell::Cell, slice};
type Callback = extern "C" fn(u32, *mut u8, usize) -> isize;

#[derive(Clone, Copy)]
struct Host { call: Callback, up: f64, dry: bool, clear_only: bool }
thread_local! { static HOST: Cell<Option<Host>> = const { Cell::new(None) }; }
pub(crate) fn pen_up_z() -> f64 { HOST.get().map_or(0., |h| h.up) }
fn host_parks_stopped_page() -> bool {
    HOST.get().is_some_and(|h| (h.call)(5, std::ptr::null_mut(), 0) == 1)
}
fn host_event(name: &str, payload: impl Serialize) {
    if let Some(h) = HOST.get() {
        if let Ok(mut data) = serde_json::to_vec(&(name, payload)) {
            (h.call)(3, data.as_mut_ptr(), data.len());
        }
    }
}
struct HostWire(Callback);
impl Read for HostWire {
    fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
        let n = (self.0)(0, out.as_mut_ptr(), out.len());
        usize::try_from(n).ok().filter(|&n| n <= out.len()).ok_or_else(|| std::io::Error::other("Serial read failed"))
    }
}
impl Write for HostWire {
    fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
        let n = (self.0)(1, data.as_ptr().cast_mut(), data.len());
        if n == data.len() as isize { Ok(data.len()) } else { Err(std::io::Error::other("Serial write failed")) }
    }
    fn flush(&mut self) -> std::io::Result<()> { Ok(()) }
}

#[derive(Deserialize)]
struct Request { job: Job, status: Status, up: f64, #[serde(default)] dry: bool }
struct HostScope;
impl Drop for HostScope { fn drop(&mut self) { HOST.set(None); } }

#[no_mangle]
pub unsafe extern "C" fn openink_run(data: *const u8, size: usize, cb: Callback) -> i32 {
    if data.is_null() || HOST.get().is_some() { return -1 }
    std::panic::catch_unwind(|| {
        let Ok(r) = serde_json::from_slice::<Request>(unsafe { slice::from_raw_parts(data, size) }) else { return -2 };
        let Some(wco) = r.status.wco else { return -3 };
        if !r.up.is_finite() || !r.job.z_down.is_finite() || r.up == r.job.z_down { return -4 }
        HOST.set(Some(Host {call: cb, up: r.up, dry: r.dry, clear_only: false}));
        let _scope = HostScope;
        let (tx, commands) = mpsc::channel();
        let (events, _rx) = mpsc::channel();
        let calibration = Calibration { origin: [0.;2], wco, registration: Registration::default() };
        tx.send(DeviceCommand::Run(r.job)).unwrap();
        let link = Link {port: Box::new(HostWire(cb)), rx: vec![], swap_xy:false};
        worker_loop(commands, events, Some((link, r.status)), Arc::new(RecoveryGate::default()), Some(calibration), None);
        0
    }).unwrap_or(-5)
}

/// Explicitly discard a retained controller queue; this call never moves an axis.
#[no_mangle]
pub extern "C" fn openink_clear_queue(cb: Callback) -> i32 {
    std::panic::catch_unwind(|| {
        HOST.set(Some(Host {call: cb, up: 0., dry: false, clear_only: true}));
        let _scope = HostScope;
        let link = Link {port: Box::new(HostWire(cb)), rx: vec![], swap_xy: false};
        match recover_session(link, Duration::from_secs(3), false, false) {
            Ok(_) => 0,
            Err(e) => { host_event("error", e); -1 }
        }
    }).unwrap_or(-5)
}

/// Original manual pen operation, on the port already owned by the UI worker.
#[no_mangle]
pub extern "C" fn openink_pen(target: f64, feed: f64, cb: Callback) -> i32 {
    std::panic::catch_unwind(|| {
        if !valid_feed(feed) || !target.is_finite() { return -2 }
        HOST.set(Some(Host {call: cb, up: 0., dry: false, clear_only: false}));
        let _scope = HostScope;
        let mut link = Link {port: Box::new(HostWire(cb)), rx: vec![], swap_xy: false};
        let mut status = Status::default();
        let command = format!("G1 G90 Z{target} F{feed}");
        let result = prepare_line(&mut link, &mut status, "G21 G90 G94")
            .and_then(|()| prepare_line(&mut link, &mut status, &command));
        if let Err(e) = result { host_event("error", e); -1 } else { 0 }
    }).unwrap_or(-5)
}

#[derive(Deserialize)]
struct ManualTravel {
    status: Status,
    points: Vec<[f64; 2]>,
    feed: f64,
    area: Option<[f64; 4]>,
    z: f64,
}

fn travel_contains(area: Option<[f64; 4]>, [x, y]: [f64; 2], tolerance: f64) -> bool {
    area.is_none_or(|[left, top, right, bottom]| {
        x >= left - tolerance && x <= right + tolerance &&
        y >= top - tolerance && y <= bottom + tolerance
    })
}

/// Move in the verified working position and keep Z unchanged. The packet
/// owner waits for ACK and a fresh, in-position Idle before the next leg.
#[no_mangle]
pub unsafe extern "C" fn openink_travel(data: *const u8, size: usize, cb: Callback) -> i32 {
    if data.is_null() || HOST.get().is_some() { return -1 }
    std::panic::catch_unwind(|| {
        let Ok(request) = serde_json::from_slice::<ManualTravel>(unsafe { slice::from_raw_parts(data, size) }) else { return -2 };
        if !valid_feed(request.feed) || !request.z.is_finite()
            || request.points.iter().flatten().any(|v| !v.is_finite()) {
            return -2;
        }
        HOST.set(Some(Host {call: cb, up: 0., dry: false, clear_only: false}));
        let _scope = HostScope;
        let mut l = Link {port: Box::new(HostWire(cb)), rx: vec![], swap_xy: false};
        let mut status = request.status;
        let expected = status.clone();
        let result = prepare_line(&mut l, &mut status, "G21 G90 G94").and_then(|()| {
            if status.wco != expected.wco || !matches!((status.position, expected.position),
                (Some([x, y, z]), Some([ex, ey, ez])) if (x-ex).hypot(y-ey) <= 0.075
                    && (z-ez).abs() <= 0.05 && (z-request.z).abs() <= 0.05
                    && travel_contains(request.area, [x, y], 0.075))
            {
                return Err("OpenInk travel start or working offset changed before motion".into());
            }
            for point in request.points {
                if !travel_contains(request.area, point, 0.0) {
                    return Err("OpenInk travel target is outside the working area".into());
                }
                travel_leg(&mut l, &mut status, point, request.feed, request.z, request.area)?;
            }
            Ok(())
        });
        if let Err(e) = result { host_event("error", e); -1 } else { 0 }
    }).unwrap_or(-5)
}

fn travel_leg(l: &mut Link, status: &mut Status, [x, y]: [f64; 2], feed: f64,
              z: f64, area: Option<[f64; 4]>) -> Result<(), String> {
    let [sx, sy, _] = status.position.ok_or("Missing travel start position")?;
    let offset = status.wco;
    let distance = (x - sx).hypot(y - sy);
    if distance < 0.0005 { return Ok(()); }
    let line = format!("G1 X{x:.4} Y{y:.4} F{feed}\n");
    l.write(line.as_bytes())?;
    let end = Instant::now() + Duration::from_secs_f64(distance * 60. / feed + 3.);
    let mut last_query = Instant::now() - Duration::from_millis(100);
    let mut last_status = Instant::now();
    let mut acknowledged = false;
    while Instant::now() < end && last_status.elapsed() < Duration::from_millis(800) {
        let ack_before_batch = acknowledged;
        for reply in l.lines()? {
            if reply == "ok" {
                if acknowledged { return Err("Duplicate travel acknowledgement".into()); }
                acknowledged = true;
                last_query = Instant::now() - Duration::from_millis(100);
                continue;
            }
            if reply.starts_with("ALARM:") || reply.starts_with("error:") || reply.starts_with("Grbl ") {
                return Err(format!("OpenInk travel interrupted: {reply}"));
            }
            if let Some(next) = parse_status(&reply, status, l.swap_xy) {
                let [px, py, pz] = next.position.ok_or("Missing travel position")?;
                let progress = ((px - sx) * (x - sx) + (py - sy) * (y - sy)) / distance;
                let lateral = ((px - sx) * (y - sy) - (py - sy) * (x - sx)).abs() / distance;
                if next.wco != offset || (pz - z).abs() > 0.05 || lateral > 0.075
                    || progress < -0.075 || progress > distance + 0.075
                    || !travel_contains(area, [px, py], 0.075) {
                    return Err("OpenInk travel position or working offset is outside the expected path".into());
                }
                if next.state != "Idle" && next.state != "Run" {
                    return Err(format!("OpenInk travel interrupted in {}", next.state));
                }
                *status = next;
                last_status = Instant::now();
                if ack_before_batch && status.state == "Idle" && (px - x).hypot(py - y) <= 0.075 {
                    return Ok(());
                }
            }
        }
        if last_query.elapsed() >= Duration::from_millis(40) {
            l.write(b"?")?;
            last_query = Instant::now();
        }
    }
    Err("OpenInk travel did not verify the endpoint".into())
}

/// A bounded 1 mm jog lets the host measure the controller's report units.
#[no_mangle]
pub extern "C" fn openink_unit_probe(cb: Callback) -> i32 {
    std::panic::catch_unwind(|| {
        HOST.set(Some(Host {call: cb, up: 0., dry: false, clear_only: false}));
        let _scope = HostScope;
        let mut link = Link {port: Box::new(HostWire(cb)), rx: vec![], swap_xy: false};
        let mut status = Status::default();
        if let Err(e) = prepare_line(&mut link, &mut status, "$J=G91 G21 X1 F60") {
            host_event("error", e);
            -1
        } else { 0 }
    }).unwrap_or(-5)
}

/// Pause and cancel an unfinished non-page movement on the owned connection.
#[no_mangle]
pub extern "C" fn openink_abort_motion(cb: Callback) -> i32 {
    std::panic::catch_unwind(|| {
        HOST.set(Some(Host {call: cb, up: 0., dry: false, clear_only: true}));
        let _scope = HostScope;
        let link = Link {port: Box::new(HostWire(cb)), rx: vec![], swap_xy: false};
        match recover_session(link, Duration::from_secs(3), true, false) {
            Ok(_) => 0,
            Err(e) => { host_event("error", e); -1 }
        }
    }).unwrap_or(-5)
}

/// Write only the idle-delay setting on an already verified, idle connection.
#[no_mangle]
pub extern "C" fn openink_idle_delay(value: u8, cb: Callback) -> i32 {
    std::panic::catch_unwind(|| {
        HOST.set(Some(Host {call: cb, up: 0., dry: false, clear_only: false}));
        let _scope = HostScope;
        let mut link = Link {port: Box::new(HostWire(cb)), rx: vec![], swap_xy: false};
        let mut status = Status::default();
        if let Err(e) = prepare_line(&mut link, &mut status, &format!("$1={value}")) {
            host_event("error", e);
            -1
        } else { 0 }
    }).unwrap_or(-5)
}
