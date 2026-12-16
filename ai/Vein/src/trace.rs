//! Opt-in structured NDJSON telemetry, black-box ring buffer, and loopback live tap.
//!
//! When disabled (the default), [`Tracer`] allocates no channel, spawns no
//! background thread, and skips serialization completely. When enabled, the
//! simulation thread emits bounded `try_send` messages so file I/O and socket
//! clients can never block or alter engine determinism.

use crate::native::{Native, UnitId};
use crate::perceptron::PerceptronTrace;
use crate::strategy::Point;
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, VecDeque};
use std::fs::{self, File, OpenOptions};
use std::io::{BufWriter, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender};
use std::thread::{self, JoinHandle};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const CHANNEL_CAPACITY: usize = 4096;
const RING_CAPACITY: usize = 4096;
const POLL_INTERVAL: Duration = Duration::from_millis(50);

/// Activation mode resolved from AI options and environment variables.
#[derive(Clone, Debug, Default)]
pub struct TraceConfig {
    /// Keep recent events in memory even if no file or socket is active.
    pub ring_only: bool,
    /// Optional NDJSON file path for post-mortem playback.
    pub record_path: Option<PathBuf>,
    /// Optional loopback TCP port (`Some(0)` requests an ephemeral port).
    pub live_port: Option<u16>,
    /// Optional directory where live discovery JSON files are written.
    pub live_dir: Option<PathBuf>,
    /// Profile name recorded in discovery descriptors.
    pub profile: String,
}

impl TraceConfig {
    /// Resolve telemetry settings from `AIOptions.lua` and `VEIN_TRACE_*` env vars.
    pub fn from_ai(ai: &Native, profile: &str) -> Self {
        let option = ai.option(c"trace");
        let env_dir = non_empty_env("VEIN_TRACE_DIR");
        let env_live = non_empty_env("VEIN_TRACE_LIVE");
        let env_live_dir = non_empty_env("VEIN_TRACE_LIVE_DIR").map(PathBuf::from);
        let env_ring = env_truthy("VEIN_TRACE_RING");

        let record_path = if let Some(dir) = env_dir {
            Some(PathBuf::from(dir).join(format!("vein-ai{}.jsonl", ai.id)))
        } else if option == "record" {
            ai.cache_path(
                &format!(
                    "traces/Vein/vein-ai{}-pid{}.jsonl",
                    ai.id,
                    std::process::id()
                ),
                true,
            )
        } else {
            None
        };

        let live_port = if let Some(spec) = env_live {
            parse_live_port(&spec)
        } else if option == "live" {
            Some(0)
        } else {
            None
        };

        let live_dir = live_port.map(|_| env_live_dir.unwrap_or_else(default_live_dir));
        let ring_only = option == "ring" || env_ring;

        Self {
            ring_only,
            record_path,
            live_port,
            live_dir,
            profile: if profile.is_empty() {
                "survey".to_owned()
            } else {
                profile.to_owned()
            },
        }
    }

    /// True if any telemetry sink is enabled.
    pub fn is_enabled(&self) -> bool {
        self.ring_only || self.record_path.is_some() || self.live_port.is_some()
    }
}

fn non_empty_env(name: &str) -> Option<String> {
    std::env::var(name)
        .ok()
        .map(|val| val.trim().to_owned())
        .filter(|val| !val.is_empty())
}

fn env_truthy(name: &str) -> bool {
    non_empty_env(name)
        .is_some_and(|val| matches!(val.to_ascii_lowercase().as_str(), "1" | "true" | "yes"))
}

fn parse_live_port(spec: &str) -> Option<u16> {
    let lower = spec.to_ascii_lowercase();
    if matches!(lower.as_str(), "auto" | "0" | "true" | "yes") {
        Some(0)
    } else {
        lower.parse::<u16>().ok().filter(|&p| p > 0)
    }
}

fn default_live_dir() -> PathBuf {
    if let Some(local) = non_empty_env("LOCALAPPDATA") {
        PathBuf::from(local).join("Vein").join("live")
    } else {
        std::env::temp_dir().join("vein-live")
    }
}

/// One branch in a priority cascade ("Why NOT?" trace).
#[derive(Clone, Debug, Serialize)]
pub struct BranchStep {
    /// Branch/function identifier (e.g. `"defend"`, `"add_tower"`).
    pub name: &'static str,
    /// `"accepted"`, `"rejected"`, or `"skipped"`.
    pub status: &'static str,
    /// Human-readable reason for acceptance or rejection.
    pub reason: String,
}

/// One candidate evaluated by a perceptron inside a decision.
#[derive(Clone, Debug, Serialize)]
pub struct PerceptronCandidate {
    /// Candidate label (e.g. site coordinates or defense template ID).
    pub label: String,
    /// Threshold compared against the perceptron score, if applicable.
    pub threshold: Option<f64>,
    /// Whether this candidate passed gating and/or was selected.
    pub accepted: bool,
    /// Optional reason if gated out before or after scoring.
    pub note: Option<String>,
    /// Full forward-pass evaluation trace.
    pub trace: PerceptronTrace,
}

/// One perceptron invocation attached to a decision.
#[derive(Clone, Debug, Serialize)]
pub struct PerceptronEval {
    /// Model key matching `init.models` (`"factory"`, `"defense.worth"`, `"defense.spend"`, `"defense.template"`, `"air"`).
    pub model: &'static str,
    /// Ordered feature names matching `trace.inputs`.
    pub feature_names: Vec<&'static str>,
    /// Evaluated candidates in ranking or inspection order.
    pub candidates: Vec<PerceptronCandidate>,
}

/// Full decision record emitted at Vein decision boundaries.
#[derive(Clone, Debug, Serialize)]
pub struct DecisionRecord {
    /// Monotonic per-AI decision identifier.
    pub decision_id: u64,
    /// Category such as `"factory_choice"`, `"constructor"`, `"defense"`, `"tech"`, `"air"`, `"production"`, `"squad_target"`.
    pub category: &'static str,
    /// Optional acting unit ID.
    pub actor_id: Option<UnitId>,
    /// Optional stable acting unit key (`"{id}@{born_frame}"`).
    pub actor_key: Option<String>,
    /// Optional target world coordinate.
    pub pos: Option<[f32; 2]>,
    /// `"accepted"`, `"rejected"`, or `"deferred"`.
    pub outcome: &'static str,
    /// Short human-readable outcome summary.
    pub summary: String,
    /// Ordered priority cascade steps.
    pub cascade: Vec<BranchStep>,
    /// Detailed perceptron evaluations.
    pub perceptrons: Vec<PerceptronEval>,
    /// Geometric, resource, or cooldown vetoes encountered.
    pub vetoes: Vec<String>,
    /// Optional minimal input fixture for generating a `cargo test`.
    pub test_fixture: Option<Value>,
}

/// One submitted engine order linked to its causing decision.
#[derive(Clone, Debug, Serialize)]
pub struct OrderRecord {
    /// Monotonic order identifier.
    pub order_id: u64,
    /// Causing decision identifier, if emitted from a traced decision.
    pub decision_id: Option<u64>,
    /// Acting unit ID.
    pub unit_id: UnitId,
    /// Stable unit key (`"{id}@{born_frame}"`).
    pub unit_key: String,
    /// Acting unit definition name.
    pub def_name: String,
    /// Order kind (`"build"`, `"repair"`, `"move"`, `"fight"`, `"attack"`, `"reclaim"`, `"guard"`, `"produce"`).
    pub order_type: &'static str,
    /// Task label (`"Mex(0)"`, `"Defense"`, `"Tech"`, `"Raid"`, etc.).
    pub task: String,
    /// Target structure/unit definition name, if applicable.
    pub target_def: Option<String>,
    /// Target unit ID, if applicable.
    pub target_unit: Option<UnitId>,
    /// Target world coordinates `[x, z]`, if applicable.
    pub pos: Option<[f32; 2]>,
    /// Building facing, if applicable.
    pub facing: Option<i32>,
}

/// Cached per-site defense score summary retained for the 1 Hz map snapshot.
#[derive(Clone, Debug, Serialize)]
pub struct SiteSnapshot {
    /// Site world X.
    pub x: f32,
    /// Site world Z.
    pub z: f32,
    /// Normalized metal/economy value.
    pub value: f32,
    /// Normalized strategic exposure.
    pub exposure: f32,
    /// Normalized local threat DPS pressure.
    pub pressure: f32,
    /// Normalized existing defense coverage.
    pub coverage: f32,
    /// Normalized economy headroom.
    pub economy: f32,
    /// Normalized frontage span.
    pub span: f32,
    /// Worth perceptron score.
    pub worth: f64,
    /// Active worth threshold.
    pub threshold: f64,
    /// Whether the site met `worth_threshold`.
    pub eligible: bool,
}

enum TraceMsg {
    Pinned(String),
    Record(String),
    Shutdown,
}

struct LiveServer {
    listener: TcpListener,
    clients: Vec<TcpStream>,
    descriptor_path: Option<PathBuf>,
}

impl LiveServer {
    fn bind(
        port: u16,
        live_dir: Option<&Path>,
        ai_id: i32,
        profile: &str,
    ) -> std::io::Result<(Self, u16)> {
        let listener = TcpListener::bind(SocketAddr::from(([127, 0, 0, 1], port)))?;
        listener.set_nonblocking(true)?;
        let bound_port = listener.local_addr()?.port();
        let descriptor_path =
            live_dir.and_then(|dir| write_descriptor(dir, ai_id, bound_port, profile).ok());
        Ok((
            Self {
                listener,
                clients: Vec::new(),
                descriptor_path,
            },
            bound_port,
        ))
    }

    fn accept_pending(&mut self, pinned: &[String], ring: &VecDeque<String>) {
        loop {
            match self.listener.accept() {
                Ok((mut stream, _)) => {
                    let _ = stream.set_nonblocking(false);
                    let _ = stream.set_nodelay(true);
                    let _ = stream.set_write_timeout(Some(Duration::from_millis(200)));
                    let mut ok = true;
                    for line in pinned.iter().chain(ring.iter()) {
                        if write_line(&mut stream, line).is_err() {
                            ok = false;
                            break;
                        }
                    }
                    if ok {
                        self.clients.push(stream);
                    }
                }
                Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => break,
                Err(_) => break,
            }
        }
    }

    fn broadcast(&mut self, line: &str) {
        self.clients
            .retain_mut(|stream| write_line(stream, line).is_ok());
    }
}

impl Drop for LiveServer {
    fn drop(&mut self) {
        if let Some(path) = &self.descriptor_path {
            let _ = fs::remove_file(path);
        }
    }
}

fn write_line(stream: &mut TcpStream, line: &str) -> std::io::Result<()> {
    stream.write_all(line.as_bytes())?;
    stream.write_all(b"\n")
}

fn write_descriptor(dir: &Path, ai_id: i32, port: u16, profile: &str) -> std::io::Result<PathBuf> {
    fs::create_dir_all(dir)?;
    let pid = std::process::id();
    let path = dir.join(format!("ai-{pid}-{ai_id}.json"));
    let started_unix_ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_millis() as u64);
    let payload = json!({
        "pid": pid,
        "ai_id": ai_id,
        "port": port,
        "profile": profile,
        "started_unix_ms": started_unix_ms,
    });
    let temp = dir.join(format!("ai-{pid}-{ai_id}.tmp"));
    fs::write(&temp, serde_json::to_vec(&payload).unwrap_or_default())?;
    if fs::rename(&temp, &path).is_err() {
        let _ = fs::write(&path, serde_json::to_vec(&payload).unwrap_or_default());
        let _ = fs::remove_file(&temp);
    }
    Ok(path)
}

fn open_record_file(path: &Path) -> Option<BufWriter<File>> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).ok()?;
    }
    let file = OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .open(path)
        .ok()?;
    Some(BufWriter::new(file))
}

struct TraceWorker {
    rx: Receiver<TraceMsg>,
    stop: Arc<AtomicBool>,
    file: Option<BufWriter<File>>,
    live: Option<LiveServer>,
    pinned: Vec<String>,
    ring: VecDeque<String>,
}

impl TraceWorker {
    fn run(mut self) {
        let mut since_flush = 0_usize;
        loop {
            if let Some(live) = &mut self.live {
                live.accept_pending(&self.pinned, &self.ring);
            }
            match self.rx.recv_timeout(POLL_INTERVAL) {
                Ok(msg) => {
                    if !self.handle_msg(msg, &mut since_flush) {
                        break;
                    }
                    while let Ok(next) = self.rx.try_recv() {
                        if !self.handle_msg(next, &mut since_flush) {
                            self.flush();
                            return;
                        }
                    }
                }
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => break,
            }
            if self.stop.load(Ordering::Acquire) {
                while let Ok(next) = self.rx.try_recv() {
                    if !self.handle_msg(next, &mut since_flush) {
                        break;
                    }
                }
                break;
            }
            if since_flush > 0 {
                self.flush();
                since_flush = 0;
            }
        }
        self.flush();
    }

    fn handle_msg(&mut self, msg: TraceMsg, since_flush: &mut usize) -> bool {
        match msg {
            TraceMsg::Pinned(line) => {
                self.write_line(&line, since_flush);
                self.pinned.push(line);
                true
            }
            TraceMsg::Record(line) => {
                self.write_line(&line, since_flush);
                if self.ring.len() == RING_CAPACITY {
                    self.ring.pop_front();
                }
                self.ring.push_back(line);
                true
            }
            TraceMsg::Shutdown => false,
        }
    }

    fn write_line(&mut self, line: &str, since_flush: &mut usize) {
        if let Some(writer) = &mut self.file {
            if writer.write_all(line.as_bytes()).is_ok() && writer.write_all(b"\n").is_ok() {
                *since_flush += 1;
                if *since_flush >= 32 {
                    let _ = writer.flush();
                    *since_flush = 0;
                }
            }
        }
        if let Some(live) = &mut self.live {
            live.accept_pending(&self.pinned, &self.ring);
            live.broadcast(line);
        }
    }

    fn flush(&mut self) {
        if let Some(writer) = &mut self.file {
            let _ = writer.flush();
        }
    }
}

/// Non-blocking per-bot telemetry handle.
pub struct Tracer {
    ai_id: i32,
    tx: Option<SyncSender<TraceMsg>>,
    stop: Arc<AtomicBool>,
    dropped: Arc<AtomicU64>,
    worker: Option<JoinHandle<()>>,
    live_port: Option<u16>,
    seq: u64,
    next_decision: u64,
    next_order: u64,
    unit_born: BTreeMap<UnitId, i32>,
}

impl Tracer {
    /// Construct a no-op tracer that spawns no thread and does no work.
    pub fn disabled(ai_id: i32) -> Self {
        Self {
            ai_id,
            tx: None,
            stop: Arc::new(AtomicBool::new(false)),
            dropped: Arc::new(AtomicU64::new(0)),
            worker: None,
            live_port: None,
            seq: 0,
            next_decision: 0,
            next_order: 0,
            unit_born: BTreeMap::new(),
        }
    }

    /// Start background writer/live server if `config.is_enabled()` is true.
    pub fn from_config(config: &TraceConfig, ai_id: i32) -> Self {
        if !config.is_enabled() {
            return Self::disabled(ai_id);
        }
        let file = config.record_path.as_deref().and_then(open_record_file);
        let (live, live_port) = config
            .live_port
            .and_then(|port| {
                LiveServer::bind(port, config.live_dir.as_deref(), ai_id, &config.profile).ok()
            })
            .map_or((None, None), |(srv, port)| (Some(srv), Some(port)));

        if !config.ring_only && file.is_none() && live.is_none() {
            return Self::disabled(ai_id);
        }

        let (tx, rx) = mpsc::sync_channel(CHANNEL_CAPACITY);
        let stop = Arc::new(AtomicBool::new(false));
        let stop_worker = Arc::clone(&stop);
        let worker = thread::Builder::new()
            .name(format!("vein-trace-{ai_id}"))
            .spawn(move || {
                TraceWorker {
                    rx,
                    stop: stop_worker,
                    file,
                    live,
                    pinned: Vec::new(),
                    ring: VecDeque::with_capacity(RING_CAPACITY),
                }
                .run();
            })
            .ok();

        if worker.is_none() {
            return Self::disabled(ai_id);
        }

        Self {
            ai_id,
            tx: Some(tx),
            stop,
            dropped: Arc::new(AtomicU64::new(0)),
            worker,
            live_port,
            seq: 0,
            next_decision: 0,
            next_order: 0,
            unit_born: BTreeMap::new(),
        }
    }

    /// True if telemetry collection is active.
    pub fn enabled(&self) -> bool {
        self.tx.is_some()
    }

    /// Bound loopback TCP port when live streaming is enabled.
    pub fn live_port(&self) -> Option<u16> {
        self.live_port
    }

    /// Number of telemetry events dropped because the channel filled up.
    #[cfg_attr(not(test), allow(dead_code))]
    pub fn dropped(&self) -> u64 {
        self.dropped.load(Ordering::Relaxed)
    }

    /// Register any newly observed team units so recycled IDs receive distinct keys.
    pub fn sync_units(&mut self, units: &[UnitId], frame: i32) {
        if !self.enabled() {
            return;
        }
        for &id in units {
            self.unit_born.entry(id).or_insert(frame);
        }
    }

    /// Mark a unit as newly created at `frame` and return its stable key.
    pub fn note_unit_born(&mut self, unit: UnitId, frame: i32) {
        if self.enabled() {
            self.unit_born.entry(unit).or_insert(frame);
        }
    }

    /// Remove a destroyed unit ID before Recoil can reuse it.
    pub fn retire_unit(&mut self, unit: UnitId) {
        self.unit_born.remove(&unit);
    }

    /// Return the stable unit key `"{id}@{born_frame}"`.
    pub fn unit_key(&self, unit: UnitId) -> String {
        match self.unit_born.get(&unit) {
            Some(&born) => format!("{unit}@{born}"),
            None => format!("{unit}@?"),
        }
    }

    /// Allocate the next monotonic decision ID.
    pub fn next_decision_id(&mut self) -> u64 {
        self.next_decision += 1;
        self.next_decision
    }

    /// Allocate the next monotonic order ID.
    pub fn next_order_id(&mut self) -> u64 {
        self.next_order += 1;
        self.next_order
    }

    /// Emit a pinned startup header (`init` or `map_survey`).
    pub fn emit_pinned(&mut self, frame: i32, kind: &str, payload: Value) {
        self.send_json(true, frame, kind, payload);
    }

    /// Emit a standard event into the ring buffer, file, and live clients.
    pub fn emit(&mut self, frame: i32, kind: &str, payload: Value) {
        self.send_json(false, frame, kind, payload);
    }

    /// Emit a log line mirrored from `ai.log`.
    pub fn log(&mut self, frame: i32, message: &str) {
        if self.enabled() {
            self.emit(frame, "log", json!({ "message": message }));
        }
    }

    /// Emit a structured decision trace.
    pub fn decision(&mut self, frame: i32, record: DecisionRecord) {
        if !self.enabled() {
            return;
        }
        if let Ok(payload) = serde_json::to_value(record) {
            self.emit(frame, "decision", payload);
        }
    }

    /// Emit a structured order trace.
    pub fn order(&mut self, frame: i32, record: OrderRecord) {
        if !self.enabled() {
            return;
        }
        if let Ok(payload) = serde_json::to_value(record) {
            self.emit(frame, "order", payload);
        }
    }

    /// Emit a construction lifecycle event (`started`, `completed`, `interrupted`).
    #[allow(clippy::too_many_arguments)]
    pub fn work_event(
        &mut self,
        frame: i32,
        event: &'static str,
        task: &str,
        builder_id: UnitId,
        target_unit: Option<UnitId>,
        def_name: String,
        pos: Point,
        reason: Option<&'static str>,
        elapsed_frames: i32,
        decision_id: Option<u64>,
    ) {
        if !self.enabled() {
            return;
        }
        let builder_key = self.unit_key(builder_id);
        self.emit(
            frame,
            "work_event",
            json!({
                "event": event,
                "task": task,
                "builder_id": builder_id,
                "builder_key": builder_key,
                "target_unit": target_unit,
                "def_name": def_name,
                "pos": [pos.x, pos.z],
                "reason": reason,
                "elapsed_frames": elapsed_frames,
                "decision_id": decision_id,
            }),
        );
    }

    fn send_json(&mut self, pinned: bool, frame: i32, kind: &str, mut payload: Value) {
        let Some(tx) = &self.tx else { return };
        self.seq += 1;
        let obj = payload.as_object_mut();
        let line = if let Some(map) = obj {
            map.insert("v".into(), json!(1));
            map.insert("seq".into(), json!(self.seq));
            map.insert("frame".into(), json!(frame));
            map.insert("ai".into(), json!(self.ai_id));
            map.insert("kind".into(), json!(kind));
            serde_json::to_string(&payload)
        } else {
            serde_json::to_string(&json!({
                "v": 1,
                "seq": self.seq,
                "frame": frame,
                "ai": self.ai_id,
                "kind": kind,
                "data": payload,
            }))
        };
        let Ok(line) = line else { return };
        let msg = if pinned {
            TraceMsg::Pinned(line)
        } else {
            TraceMsg::Record(line)
        };
        if tx.try_send(msg).is_err() {
            self.dropped.fetch_add(1, Ordering::Relaxed);
        }
    }
}

impl Drop for Tracer {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
        if let Some(tx) = self.tx.take() {
            let _ = tx.try_send(TraceMsg::Shutdown);
        }
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{BufRead, BufReader};

    #[test]
    fn disabled_tracer_spawns_no_worker_and_drops_nothing() {
        let mut tracer = Tracer::disabled(0);
        assert!(!tracer.enabled());
        assert!(tracer.worker.is_none());
        assert!(tracer.live_port().is_none());
        tracer.emit(30, "log", json!({ "message": "ignored" }));
        assert_eq!(tracer.dropped(), 0);
    }

    #[test]
    fn file_tracer_writes_valid_ndjson_lines() {
        let dir = std::env::temp_dir().join(format!("vein-trace-file-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("vein-ai0.jsonl");
        let config = TraceConfig {
            ring_only: false,
            record_path: Some(path.clone()),
            live_port: None,
            live_dir: None,
            profile: "survey".into(),
        };
        {
            let mut tracer = Tracer::from_config(&config, 0);
            assert!(tracer.enabled());
            tracer.emit_pinned(0, "init", json!({ "profile": "survey" }));
            tracer.log(30, "hello world");
        }
        let text = fs::read_to_string(&path).unwrap();
        let lines: Vec<Value> = text
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(lines.len(), 2);
        assert_eq!(lines[0]["kind"], "init");
        assert_eq!(lines[1]["kind"], "log");
        assert_eq!(lines[1]["message"], "hello world");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn live_tracer_replays_pinned_and_ring_then_streams_new_events() {
        let dir = std::env::temp_dir().join(format!("vein-trace-live-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let config = TraceConfig {
            ring_only: true,
            record_path: None,
            live_port: Some(0),
            live_dir: Some(dir.clone()),
            profile: "survey".into(),
        };
        let mut tracer = Tracer::from_config(&config, 1);
        let port = tracer.live_port().expect("live port");
        let descriptor = dir.join(format!("ai-{}-1.json", std::process::id()));
        assert!(descriptor.is_file());

        tracer.emit_pinned(0, "init", json!({ "faction": "arm" }));
        tracer.log(30, "buffered-event");
        thread::sleep(Duration::from_millis(80));

        let stream = TcpStream::connect(SocketAddr::from(([127, 0, 0, 1], port))).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let mut reader = BufReader::new(stream);
        let mut first = String::new();
        let mut second = String::new();
        reader.read_line(&mut first).unwrap();
        reader.read_line(&mut second).unwrap();
        assert_eq!(
            serde_json::from_str::<Value>(&first).unwrap()["kind"],
            "init"
        );
        assert_eq!(
            serde_json::from_str::<Value>(&second).unwrap()["message"],
            "buffered-event"
        );

        tracer.log(60, "live-event");
        let mut third = String::new();
        reader.read_line(&mut third).unwrap();
        assert_eq!(
            serde_json::from_str::<Value>(&third).unwrap()["message"],
            "live-event"
        );

        drop(tracer);
        assert!(!descriptor.exists());
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn retired_unit_ids_receive_new_keys_when_reused() {
        let mut tracer = Tracer::from_config(
            &TraceConfig {
                ring_only: true,
                ..TraceConfig::default()
            },
            0,
        );
        tracer.sync_units(&[42], 90);
        assert_eq!(tracer.unit_key(42), "42@90");
        tracer.retire_unit(42);
        tracer.sync_units(&[42], 300);
        assert_eq!(tracer.unit_key(42), "42@300");
    }
}
