# OpenInk GRBL controller for Windows

Source: [OpenInk Studio 0.5.2](https://github.com/EmberCollective/openink-studio/tree/85f70791e2529d90f1110815dd683d24e99bcea1/desktop/src). Upstream commit: `85f70791e2529d90f1110815dd683d24e99bcea1`. The upstream license accompanies this crate.

`device.rs`, `positioning.rs`, and `job_timing.rs` contain the desktop controller and its protocol tests. The local `Document` holds only the stroke geometry consumed by the controller. The synchronous C ABI in `bridge.rs` borrows the Qt serial worker for the duration of one job. Neither a second process nor a second serial port is opened.

InkStruct supplies registered millimetre XY coordinates, the measured report units and Z axis, pen heights, and feeds. The worker owns command generation, acknowledgement handling, streaming, and stop recovery. In embedded mode it preserves the device work offset after a stop and reports stroke boundaries to the page journal. The journal records the last physically confirmed stroke and the last stroke that might have reached the planner. In case of a journal error the worker stops adding strokes, drains issued movement and returns the fresh stationary state to InkStruct's parking routine.

From this directory, run `cargo test --locked` and `cargo build --release --locked`. The Windows application build compiles and includes the DLL.
