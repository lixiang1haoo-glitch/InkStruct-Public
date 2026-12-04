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
        let result = prepare_line(&mut link, &mut status, "G21")
            .and_then(|()| prepare_line(&mut link, &mut status, &command));
        if let Err(e) = result { host_event("error", e); -1 } else { 0 }
    }).unwrap_or(-5)
}
